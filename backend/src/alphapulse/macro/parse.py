"""Pure parsers for each source's JSON. Numbers are read as `Decimal`, never through float."""

import json
from collections.abc import Mapping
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


@dataclass(frozen=True)
class CpiRow:
    base_year: str
    period_start: date
    index: Decimal | None
    inflation: Decimal | None


@dataclass(frozen=True)
class CpiPage:
    rows: list[CpiRow]
    page: int
    total_pages: int
    total_records: int


@dataclass(frozen=True)
class WpiRow:
    base_year: str
    period_start: date
    index: Decimal | None


@dataclass(frozen=True)
class WpiPage:
    rows: list[WpiRow]
    page: int
    total_pages: int
    total_records: int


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


def _number(raw: object) -> Decimal | None:
    """A number sent as a string or as JSON. Null, blank, `NA` and the like become None."""
    if isinstance(raw, str):
        try:
            raw = Decimal(raw.strip())
        except InvalidOperation:
            return None
    return raw if isinstance(raw, Decimal) and raw.is_finite() else None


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


def mospi_cpi(content: bytes, expected: Mapping[str, str | None]) -> CpiPage:
    """One page of MOSPI's CPI. Every row must carry the `expected` labels, so a row that came
    through a filter MOSPI ignored is an error rather than part of the series.
    """
    data = _load(content)
    if not isinstance(data, dict):
        raise MacroParseError(f"MOSPI error: {data}")
    if data.get("statusCode") is not True:
        reason = data.get("msg") or data.get("message") or data.get("error") or data
        raise MacroParseError(f"MOSPI error: {reason}")
    meta = data.get("meta_data")
    if not isinstance(data.get("data"), list) or not isinstance(meta, dict):
        raise MacroParseError("MOSPI CPI answer has no data list or no meta_data")
    try:
        page, total_pages, total_records = (
            int(meta[key]) for key in ("page", "totalPages", "totalRecords")
        )
    except (KeyError, TypeError, ValueError) as error:
        raise MacroParseError(f"MOSPI CPI meta_data is incomplete: {meta}") from error
    rows = []
    for row in data["data"]:
        if not isinstance(row, dict):
            raise MacroParseError(f"MOSPI CPI row is not an object: {row!r}")
        where = f"{row.get('month')} {row.get('year')}"
        for field, label in expected.items():
            if row.get(field) != label:
                raise MacroParseError(f"{where} row has {field} {row.get(field)!r}, not {label!r}")
        try:
            month = date(int(row["year"]), _MONTHS[row["month"]], 1)
            base_year = row["base_year"]
        except (KeyError, TypeError, ValueError) as error:
            raise MacroParseError(f"{where} row has no known month or base year") from error
        rows.append(
            CpiRow(
                base_year=str(base_year),
                period_start=month,
                index=_number(row.get("index")),
                inflation=_number(row.get("inflation")),
            )
        )
    return CpiPage(rows, page, total_pages, total_records)


@dataclass(frozen=True)
class _MospiAnswer:
    rows: list[Any]
    page: int
    total_pages: int
    total_records: int


def _mospi_answer(content: bytes, dataset: str) -> _MospiAnswer:
    """One page of a MOSPI query that always has rows. A refusal, or an answer without rows,
    is an error.
    """
    data = _load(content)
    if not isinstance(data, dict):
        raise MacroParseError(f"MOSPI error: {data}")
    if data.get("statusCode") is not True:
        reason = data.get("msg") or data.get("message") or data.get("error") or data
        raise MacroParseError(f"MOSPI error: {reason}")
    meta = data.get("meta_data")
    # Filter codes are not validated, so a code MOSPI has dropped answers "No Data Found" with
    # no meta_data rather than an error.
    if not isinstance(data.get("data"), list) or not isinstance(meta, dict):
        raise MacroParseError(
            f"MOSPI {dataset} answer has no data list or meta_data: {data.get('msg')}"
        )
    try:
        page, total_pages, total_records = (
            int(meta[key]) for key in ("page", "totalPages", "totalRecords")
        )
    except (KeyError, TypeError, ValueError) as error:
        raise MacroParseError(f"MOSPI {dataset} meta_data is incomplete: {meta}") from error
    if total_records == 0:
        raise MacroParseError(f"MOSPI {dataset} answer has no rows: {data.get('msg')}")
    return _MospiAnswer(data["data"], page, total_pages, total_records)


def mospi_wpi(content: bytes, expected: Mapping[str, str | None]) -> WpiPage:
    """One page of MOSPI's WPI. Every row must carry each `expected` field with that value, so
    a group, item or other-base row that came through a filter MOSPI ignored is an error.
    """
    answer = _mospi_answer(content, "WPI")
    rows = []
    for row in answer.rows:
        if not isinstance(row, dict):
            raise MacroParseError(f"MOSPI WPI row is not an object: {row!r}")
        where = f"{row.get('month')} {row.get('year')}"
        for field, label in expected.items():
            if field not in row:
                raise MacroParseError(f"{where} row has no {field}")
            if row[field] != label:
                raise MacroParseError(f"{where} row has {field} {row[field]!r}, not {label!r}")
        # A null value is a month without one. A missing key means the shape changed.
        if "index_value" not in row:
            raise MacroParseError(f"{where} row has no index_value")
        try:
            month = date(int(row["year"]), _MONTHS[row["month"]], 1)
            base_year = row["base_year"]
        except (KeyError, TypeError, ValueError) as error:
            raise MacroParseError(f"{where} row has no known month or base year") from error
        rows.append(WpiRow(str(base_year), month, _number(row["index_value"])))
    return WpiPage(rows, answer.page, answer.total_pages, answer.total_records)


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
