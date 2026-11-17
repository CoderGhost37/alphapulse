"""Pure parsers for each source's JSON. Numbers are read as `Decimal`, never through float."""

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

_MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ),
        start=1,
    )
}


class MacroParseError(ValueError):
    """A response did not have the shape this parser knows."""


@dataclass(frozen=True)
class Point:
    period_start: date
    value: Decimal


@dataclass(frozen=True)
class IipRow:
    base_year: str
    type: str
    category: str
    sub_category: str
    month: date
    index: Decimal | None
    growth_rate: Decimal | None


@dataclass(frozen=True)
class IipPage:
    rows: list[IipRow]
    total_pages: int


def _load(content: bytes) -> Any:
    try:
        return json.loads(content, parse_float=Decimal, parse_int=Decimal)
    except json.JSONDecodeError as error:
        raise MacroParseError(f"not JSON: {error}") from error


def world_bank(content: bytes) -> list[Point]:
    """Annual points from one indicator for one country. Years without a value are left out."""
    data = _load(content)
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise MacroParseError("expected [paging, rows]")
    if "message" in data[0]:
        raise MacroParseError(f"World Bank error: {data[0]['message']}")
    if len(data) < 2 or data[1] is None:
        return []
    if int(data[0].get("pages", 1)) > 1:
        raise MacroParseError("the response has more than one page; raise per_page")
    points = []
    for row in data[1]:
        if row.get("value") is None:
            continue
        points.append(Point(date(int(row["date"]), 1, 1), Decimal(row["value"])))
    return sorted(points, key=lambda point: point.period_start)


def imf(content: bytes, indicator: str, country: str) -> list[Point]:
    """Annual points for one country, projections included. A missing country gives none."""
    data = _load(content)
    try:
        by_country = data["values"][indicator]
    except (KeyError, TypeError) as error:
        raise MacroParseError(f"no values for {indicator}") from error
    years = by_country.get(country, {})
    return sorted(
        (Point(date(int(year), 1, 1), Decimal(value)) for year, value in years.items()),
        key=lambda point: point.period_start,
    )


def _number(text: str) -> Decimal | None:
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError):
        return None
    return value if value.is_finite() else None


def mospi_iip(content: bytes) -> IipPage:
    """One page of monthly IIP. Numbers arrive as strings; a blank or `NA` one becomes None."""
    data = _load(content)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise MacroParseError(
            f"MOSPI error: {data.get('message') if isinstance(data, dict) else data}"
        )
    rows = []
    for row in data["data"]:
        month = _MONTHS.get(row["month"])
        if month is None:
            raise MacroParseError(f"unknown month {row['month']!r}")
        rows.append(
            IipRow(
                base_year=row["base_year"],
                type=row["type"],
                category=row["category"],
                sub_category=row.get("sub_category") or "",
                month=date(int(row["year"]), month, 1),
                index=_number(row.get("index", "")),
                growth_rate=_number(row.get("growth_rate", "")),
            )
        )
    # A year with no data comes back as {"data": [], "msg": "No Data Found"}, no meta_data.
    meta = data.get("meta_data") or {}
    return IipPage(rows=rows, total_pages=int(meta.get("totalPages", 0)))


def fred(content: bytes) -> list[Point]:
    """Monthly points. FRED marks a month without a value, such as the current one, with `.`."""
    data = _load(content)
    if not isinstance(data, dict) or not isinstance(data.get("observations"), list):
        raise MacroParseError("expected FRED observations")
    points = []
    for row in data["observations"]:
        value = _number(row["value"])
        if value is None:
            continue
        day = date.fromisoformat(row["date"])
        if day.day != 1:
            raise MacroParseError(f"{row['date']} is not the first of a month")
        points.append(Point(day, value))
    return points
