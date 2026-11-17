"""The macro parsers on responses saved from each source on 17 Nov 2026."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from alphapulse.macro import parse

FIXTURES = Path(__file__).parent / "fixtures" / "macro"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_world_bank_points_are_exact_decimals_by_year_without_empty_years() -> None:
    points = parse.world_bank(fixture("wb-gdp-ind.json"))

    assert len(points) == 65
    assert points[-1] == parse.Point(date(2025, 1, 1), Decimal("7.56666179284244"))
    assert points == sorted(points, key=lambda point: point.period_start)


def test_a_world_bank_error_message_is_an_error_not_an_empty_series() -> None:
    body = json.dumps(
        [{"message": [{"id": "120", "key": "Invalid value", "value": "The provided parameter"}]}]
    ).encode()

    with pytest.raises(parse.MacroParseError, match="World Bank error"):
        parse.world_bank(body)


def test_a_world_bank_answer_with_no_rows_is_an_empty_series() -> None:
    assert parse.world_bank(b'[{"page": 1, "pages": 0, "total": 0}, null]') == []


def test_imf_points_include_projections_for_the_one_country() -> None:
    points = parse.imf(fixture("imf-ngdp-rpch.json"), "NGDP_RPCH", "IND")

    by_year = {point.period_start.year: point.value for point in points}
    assert by_year[2026] == Decimal("7")
    assert max(by_year) >= 2030
    assert parse.imf(fixture("imf-ngdp-rpch.json"), "NGDP_RPCH", "XXX") == []


def test_imf_without_the_indicator_is_an_error() -> None:
    with pytest.raises(parse.MacroParseError, match="PCPIPCH"):
        parse.imf(fixture("imf-ngdp-rpch.json"), "PCPIPCH", "IND")


def test_mospi_rows_carry_their_month_category_and_string_numbers_as_decimals() -> None:
    page = parse.mospi_iip(fixture("mospi-iip-2026.json"))

    assert page.total_pages == 1
    general = next(row for row in page.rows if row.type == "General")
    assert general == parse.IipRow(
        base_year="2022-23",
        type="General",
        category="General",
        sub_category="",
        month=date(2026, 9, 1),
        index=Decimal("124.3"),
        growth_rate=Decimal("6.7"),
    )


def test_mospi_blank_and_na_numbers_become_none() -> None:
    body = {
        "data": [
            {
                "base_year": "2022-23",
                "year": 2026,
                "month": "March",
                "type": "Sectoral",
                "category": "Mining",
                "sub_category": "",
                "index": "NA",
                "growth_rate": "",
            }
        ],
        "meta_data": {"totalPages": 1},
    }
    (row,) = parse.mospi_iip(json.dumps(body).encode()).rows

    assert (row.month, row.index, row.growth_rate) == (date(2026, 3, 1), None, None)


def test_a_mospi_year_without_data_is_an_empty_page() -> None:
    page = parse.mospi_iip(b'{"data": [], "msg": "No Data Found", "statusCode": true}')

    assert (page.rows, page.total_pages) == ([], 0)


def test_mospi_refusal_is_an_error() -> None:
    body = b'{"success": false, "message": "Limit cannot be greater than 200"}'

    with pytest.raises(parse.MacroParseError, match="Limit cannot be greater than 200"):
        parse.mospi_iip(body)


def test_fred_points_skip_months_without_a_value() -> None:
    points = parse.fred(fixture("fred-dgs10-monthly.json"))

    assert points[0] == parse.Point(date(2000, 1, 1), Decimal("6.66"))
    assert points[-1] == parse.Point(date(2026, 10, 1), Decimal("5.13"))
    assert date(2026, 11, 1) not in {point.period_start for point in points}


def test_fred_without_observations_is_an_error() -> None:
    with pytest.raises(parse.MacroParseError, match="FRED"):
        parse.fred(b'{"error_code": 400, "error_message": "Bad Request."}')
