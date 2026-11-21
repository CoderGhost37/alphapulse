"""The macro parsers on responses saved from each source on 17 Nov 2026."""

import json
import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from alphapulse.macro import catalogue, parse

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


# The IMF Data API's answer to the macro_imf job's one request, saved on 21 Nov 2026: the
# September 2026 WEO, every catalogue indicator for India, the US, China and the world.
IMF_WEO = "imf-weo-sdmx.json"


def imf_body(change: Callable[[dict[str, Any]], None]) -> bytes:
    data = json.loads(fixture(IMF_WEO))
    change(data["data"])
    return json.dumps(data).encode()


def test_imf_points_are_exact_decimals_by_year_with_projections() -> None:
    series = parse.imf(fixture(IMF_WEO))

    india = series["IND", "NGDP_RPCH"]
    by_year = {point.period_start: point.value for point in india}
    assert (min(by_year), max(by_year), len(by_year)) == (date(1980, 1, 1), date(2031, 1, 1), 52)
    assert by_year[date(2025, 1, 1)] == Decimal("7.818816")
    assert india == sorted(india, key=lambda point: point.period_start)
    assert len(series["G001", "PCPIPCH"]) == 52
    # The IMF sends no world current account balance for this key.
    assert ("G001", "BCA_NGDPD") not in series
    assert len(series) == 11


def test_imf_series_without_values_are_left_out() -> None:
    def blank_india_growth(data: dict[str, Any]) -> None:
        for observation in data["dataSets"][0]["series"]["2:1:0"]["observations"].values():
            observation[0] = None

    assert ("IND", "NGDP_RPCH") not in parse.imf(imf_body(blank_india_growth))


def reorder_dimensions(data: dict[str, Any]) -> None:
    dimensions = data["structures"][0]["dimensions"]["series"]
    dimensions[0]["keyPosition"], dimensions[1]["keyPosition"] = 1, 0


def quarterly(data: dict[str, Any]) -> None:
    data["structures"][0]["dimensions"]["series"][2]["values"][0]["id"] = "Q"


def scaled(data: dict[str, Any]) -> None:
    (scale,) = (a for a in data["structures"][0]["attributes"]["series"] if a["id"] == "SCALE")
    scale["values"][0]["id"] = "6"


def quarter_period(data: dict[str, Any]) -> None:
    data["structures"][0]["dimensions"]["observation"][0]["values"][0]["value"] = "1997-Q1"


def two_data_sets(data: dict[str, Any]) -> None:
    data["dataSets"].append(data["dataSets"][0])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        pytest.param(reorder_dimensions, "expected series keyed COUNTRY.INDICATOR.FREQUENCY"),
        pytest.param(quarterly, "has frequency 'Q', not annual"),
        pytest.param(scaled, "is scaled, and AlphaPulse never converts units"),
        pytest.param(quarter_period, "has period '1997-Q1', not a year"),
        pytest.param(two_data_sets, "expected one SDMX-JSON data set and structure"),
    ],
)
def test_an_imf_answer_of_another_shape_is_an_error(
    change: Callable[[dict[str, Any]], None], reason: str
) -> None:
    with pytest.raises(parse.MacroParseError, match=re.escape(reason)):
        parse.imf(imf_body(change))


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


def cpi_body(rows: list[dict[str, object]], **meta: int) -> bytes:
    page = {"page": 1, "totalRecords": len(rows), "totalPages": 1, "recordPerPage": 100}
    body = {"data": rows, "meta_data": page | meta, "msg": "", "statusCode": True}
    return json.dumps(body).encode()


CPI_OCTOBER = json.loads(fixture("mospi-cpi-2024.json"))["data"][0]


def test_mospi_cpi_rows_are_decimals_by_month_and_null_inflation_stays_none() -> None:
    page = parse.mospi_cpi(fixture("mospi-cpi-2024.json"), catalogue.CPI_ROW)

    assert (page.page, page.total_pages, page.total_records, len(page.rows)) == (1, 1, 22, 22)
    assert page.rows[0] == parse.CpiRow(
        "2024", date(2026, 10, 1), Decimal("110.05"), Decimal("6.09")
    )
    assert page.rows[-1] == parse.CpiRow("2024", date(2025, 1, 1), Decimal("101.67"), None)


def test_mospi_cpi_numbers_sent_as_json_numbers_stay_exact() -> None:
    row = CPI_OCTOBER | {"index": "PLACEHOLDER", "inflation": " "}
    body = cpi_body([row]).replace(b'"PLACEHOLDER"', b"110.05")

    (parsed,) = parse.mospi_cpi(body, catalogue.CPI_ROW).rows

    assert (parsed.index, parsed.inflation) == (Decimal("110.05"), None)


def test_a_mospi_cpi_page_without_data_is_empty() -> None:
    body = b'{"data": [], "meta_data": {"page": 1, "totalRecords": 0, "totalPages": 1}, '
    body += b'"msg": "No Data Found", "statusCode": true}'

    page = parse.mospi_cpi(body, catalogue.CPI_ROW)

    assert (page.rows, page.total_pages, page.total_records) == ([], 1, 0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sector", "Rural"),
        ("state", "Kerala"),
        ("base_year", "2012"),
        ("series", "Back"),
        ("division", "Food and beverages"),
        ("group", "Food"),
    ],
)
def test_a_mospi_cpi_row_outside_the_headline_is_an_error(field: str, value: str) -> None:
    body = cpi_body([CPI_OCTOBER, CPI_OCTOBER | {"month": "September", field: value}])

    with pytest.raises(parse.MacroParseError, match=f"September 2026 row has {field} '{value}'"):
        parse.mospi_cpi(body, catalogue.CPI_ROW)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b'{"success": false, "message": "Limit cannot be greater than 200"}', "Limit cannot"),
        (b'{"msg": "Too many requests.", "statusCode": false, "retryAfter": 60}', "Too many"),
        (b'{"data": [], "msg": "No Data Found", "statusCode": true}', "no meta_data"),
        (b'{"data": [], "meta_data": {"page": 1}, "statusCode": true}', "incomplete"),
    ],
)
def test_a_mospi_cpi_refusal_or_partial_answer_is_an_error(body: bytes, reason: str) -> None:
    with pytest.raises(parse.MacroParseError, match=reason):
        parse.mospi_cpi(body, catalogue.CPI_ROW)


def wpi_body(rows: list[dict[str, object]], **meta: int) -> bytes:
    page = {"page": 1, "totalRecords": len(rows), "totalPages": 1, "recordPerPage": 200}
    body = {"data": rows, "meta_data": page | meta, "msg": "", "statusCode": True}
    return json.dumps(body).encode()


WPI_OCTOBER = json.loads(fixture("mospi-wpi-2022-23.json"))["data"][0]


def test_mospi_wpi_rows_are_exact_decimals_by_month_on_their_base() -> None:
    page = parse.mospi_wpi(fixture("mospi-wpi-2022-23.json"), catalogue.WPI_ROW)

    assert (page.page, page.total_pages, page.total_records, len(page.rows)) == (1, 1, 43, 43)
    assert page.rows[0] == parse.WpiRow("2022-23", date(2026, 10, 1), Decimal("113.3"))
    assert page.rows[-1] == parse.WpiRow("2022-23", date(2023, 4, 1), Decimal("99.0"))


@pytest.mark.parametrize(
    ("sent", "value"),
    [
        (None, None),
        ("", None),
        ("NA", None),
        (" 113.3 ", Decimal("113.3")),
    ],
)
def test_a_missing_mospi_wpi_value_is_none_and_a_present_one_is_exact(
    sent: str | None, value: Decimal | None
) -> None:
    body = wpi_body([WPI_OCTOBER | {"index_value": sent}])

    (row,) = parse.mospi_wpi(body, catalogue.WPI_ROW).rows

    assert row.index == value


def test_a_mospi_wpi_value_sent_as_a_json_number_stays_exact() -> None:
    body = wpi_body([WPI_OCTOBER | {"index_value": "PLACEHOLDER"}])

    (row,) = parse.mospi_wpi(body.replace(b'"PLACEHOLDER"', b"113.3"), catalogue.WPI_ROW).rows

    assert str(row.index) == "113.3"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("major_group", "Primary articles"),
        ("group", "Food articles"),
        ("sub_group", "Food grains"),
        ("sub_sub_group", "Cereals"),
        ("item", "Paddy"),
        ("base_year", "2011-12"),
    ],
)
def test_a_mospi_wpi_row_outside_the_headline_is_an_error(field: str, value: str) -> None:
    body = wpi_body([WPI_OCTOBER, WPI_OCTOBER | {"month": "September", field: value}])

    with pytest.raises(parse.MacroParseError, match=f"September 2026 row has {field} '{value}'"):
        parse.mospi_wpi(body, catalogue.WPI_ROW)


def test_a_mospi_wpi_row_without_an_index_value_field_is_an_error() -> None:
    row = {key: value for key, value in WPI_OCTOBER.items() if key != "index_value"}

    with pytest.raises(parse.MacroParseError, match="October 2026 row has no index_value"):
        parse.mospi_wpi(wpi_body([row | {"index": "113.3"}]), catalogue.WPI_ROW)


def test_a_mospi_wpi_row_in_the_2011_12_shape_is_an_error() -> None:
    row = {key: value for key, value in WPI_OCTOBER.items() if key != "major_group"}
    body = wpi_body([row | {"majorgroup": "Wholesale Price Index"}])

    with pytest.raises(parse.MacroParseError, match="October 2026 row has no major_group"):
        parse.mospi_wpi(body, catalogue.WPI_ROW)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b'{"success": false, "message": "Limit cannot be greater than 200"}', "Limit cannot"),
        (b'{"msg": "Too many requests.", "statusCode": false, "retryAfter": 60}', "Too many"),
        (b'{"data": [], "msg": "No Data Found", "statusCode": true}', "No Data Found"),
        (b'{"data": [], "meta_data": {"page": 1}, "statusCode": true}', "incomplete"),
        (
            b'{"data": [], "meta_data": {"page": 1, "totalRecords": 0, "totalPages": 0}, '
            b'"msg": "No Data Found", "statusCode": true}',
            "has no rows",
        ),
    ],
)
def test_a_mospi_wpi_refusal_or_empty_answer_is_an_error(body: bytes, reason: str) -> None:
    with pytest.raises(parse.MacroParseError, match=reason):
        parse.mospi_wpi(body, catalogue.WPI_ROW)


MANUFACTURING_GVA = fixture("mospi-gva-quarterly-manufacturing.json")
GVA_MANUFACTURING_ROW = {**catalogue.GVA_ROW, "industry": "Manufacturing"}
GVA_Q1_2026_27 = json.loads(MANUFACTURING_GVA)["data"][0]


def test_mospi_gva_rows_are_exact_crore_by_quarter_of_the_financial_year() -> None:
    page = parse.mospi_gva(MANUFACTURING_GVA, GVA_MANUFACTURING_ROW)

    assert (page.page, page.total_pages, page.total_records, len(page.rows)) == (1, 1, 17, 17)
    by_quarter = {point.period_start: point.value for point in page.rows}
    # Q1 2022-23 is April to June 2022, and Q4 2025-26 is January to March 2026.
    assert by_quarter[date(2022, 4, 1)] == Decimal("747011")
    assert by_quarter[date(2026, 1, 1)] == Decimal("1347502")
    assert by_quarter[date(2026, 4, 1)] == Decimal("1024417")
    assert sorted(by_quarter) == [
        date(year, month, 1)
        for year in range(2022, 2027)
        for month in (1, 4, 7, 10)
        if date(2022, 4, 1) <= date(year, month, 1) <= date(2026, 4, 1)
    ]


def gva_body(rows: list[dict[str, object]], **meta: int) -> bytes:
    page = {"page": 1, "totalRecords": len(rows), "totalPages": 1, "recordPerPage": 200}
    body = {"data": rows, "meta_data": page | meta, "msg": "", "statusCode": True}
    return json.dumps(body).encode()


@pytest.mark.parametrize(
    ("year", "quarter", "start"),
    [
        ("2025-26", "Q1", date(2025, 4, 1)),
        ("2025-26", "Q2", date(2025, 7, 1)),
        ("2025-26", "Q3", date(2025, 10, 1)),
        ("2025-26", "Q4", date(2026, 1, 1)),
        ("1999-00", "Q4", date(2000, 1, 1)),
        ("2099-00", "Q3", date(2099, 10, 1)),
        ("2099-00", "Q4", date(2100, 1, 1)),
    ],
)
def test_a_mospi_gva_quarter_starts_on_its_first_day(year: str, quarter: str, start: date) -> None:
    body = gva_body([GVA_Q1_2026_27 | {"year": year, "quarter": quarter}])

    (point,) = parse.mospi_gva(body, GVA_MANUFACTURING_ROW).rows

    assert point.period_start == start


@pytest.mark.parametrize(
    ("year", "quarter"),
    [
        ("2025-27", "Q1"),
        ("2099-01", "Q1"),
        ("2025", "Q1"),
        ("25-26", "Q1"),
        ("2025-26 ", "Q1"),
        (2025, "Q1"),
        (None, "Q1"),
        ("2025-26", "Q5"),
        ("2025-26", "Q0"),
        ("2025-26", "q1"),
        ("2025-26", 1),
        ("2025-26", None),
    ],
)
def test_a_mospi_gva_row_without_a_financial_year_quarter_is_an_error(
    year: object, quarter: object
) -> None:
    body = gva_body([GVA_Q1_2026_27 | {"year": year, "quarter": quarter}])

    with pytest.raises(parse.MacroParseError, match="names no quarter of a financial year"):
        parse.mospi_gva(body, GVA_MANUFACTURING_ROW)


@pytest.mark.parametrize("value", [None, "", "NA", "NaN", "Infinity", "-", True, [1024417]])
def test_a_mospi_gva_quarter_without_a_constant_price_is_an_error(value: object) -> None:
    body = gva_body([GVA_Q1_2026_27 | {"constant_price": value}])

    with pytest.raises(parse.MacroParseError, match="2026-27 Q1 row has constant_price"):
        parse.mospi_gva(body, GVA_MANUFACTURING_ROW)


def test_a_mospi_gva_row_without_a_constant_price_field_is_an_error() -> None:
    row = {key: value for key, value in GVA_Q1_2026_27.items() if key != "constant_price"}

    with pytest.raises(parse.MacroParseError, match="2026-27 Q1 row has constant_price None"):
        parse.mospi_gva(gva_body([row]), GVA_MANUFACTURING_ROW)


def test_a_mospi_gva_value_sent_as_a_json_number_stays_exact() -> None:
    body = gva_body([GVA_Q1_2026_27 | {"constant_price": "PLACEHOLDER"}])

    rows = parse.mospi_gva(body.replace(b'"PLACEHOLDER"', b"1024417.5"), GVA_MANUFACTURING_ROW).rows

    assert str(rows[0].value) == "1024417.5"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("industry", "Construction"),
        ("industry", "Total Gross Value Added"),
        ("revision", "Provisional Estimates"),
        ("subindustry", "Manufacture of Food Products"),
        ("institutional_sector", "Households"),
        ("frequency", "Annual"),
        ("series", "Back"),
        ("base_year", "2011-12"),
        ("indicator", "GVA Growth Rate"),
        ("unit", "₹ Lakh"),
    ],
)
def test_a_mospi_gva_row_outside_the_requested_industry_is_an_error(field: str, value: str) -> None:
    body = gva_body([GVA_Q1_2026_27 | {"quarter": "Q2"}, GVA_Q1_2026_27 | {field: value}])

    with pytest.raises(parse.MacroParseError, match=f"2026-27 Q1 row has {field} '{value}'"):
        parse.mospi_gva(body, GVA_MANUFACTURING_ROW)


@pytest.mark.parametrize("field", [*catalogue.GVA_ROW, "industry"])
def test_a_mospi_gva_row_missing_a_labelled_field_is_an_error(field: str) -> None:
    row = {key: value for key, value in GVA_Q1_2026_27.items() if key != field}

    with pytest.raises(parse.MacroParseError, match=f"2026-27 Q1 row has no {field}"):
        parse.mospi_gva(gva_body([row]), GVA_MANUFACTURING_ROW)


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b'{"msg": "Too many requests.", "statusCode": false, "retryAfter": 60}', "Too many"),
        (b'{"success": false, "message": "Limit cannot be greater than 200"}', "Limit cannot"),
        (b'{"data": [], "msg": "No Data Found", "statusCode": true}', "No Data Found"),
        (b'{"data": [], "meta_data": {"page": 1}, "statusCode": true}', "incomplete"),
        (
            b'{"data": [], "meta_data": {"page": 1, "totalRecords": 0, "totalPages": 0}, '
            b'"msg": "No Data Found", "statusCode": true}',
            "MOSPI GVA answer has no rows",
        ),
        (
            b'{"data": ["2026-27"], "meta_data": {"page": 1, "totalRecords": 1, "totalPages": 1}, '
            b'"statusCode": true}',
            "row is not an object",
        ),
    ],
)
def test_a_mospi_gva_refusal_or_empty_answer_is_an_error(body: bytes, reason: str) -> None:
    with pytest.raises(parse.MacroParseError, match=reason):
        parse.mospi_gva(body, GVA_MANUFACTURING_ROW)
