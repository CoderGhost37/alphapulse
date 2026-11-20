"""Activity acceleration (funnel factor 2): the maths on a series' levels, choosing a sector's
series over HTTP, values as known at the moment asked, and what is refused.
"""

from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.api import create_app
from alphapulse.macro import catalogue
from alphapulse.models import AuditLog, MacroObservation, MacroSeries, RawArtifact
from alphapulse.models.enums import MacroFrequency, Source
from alphapulse.scoring.activity import SUGGESTIONS, ActivityStatus, measure
from alphapulse.settings import Settings
from alphapulse.universe.sectors import SECTORS

# 10:00 IST on 19 Nov 2026.
NOW = datetime(2026, 11, 19, 4, 30, tzinfo=UTC)
CAPITAL_GOODS = catalogue.iip_series(
    catalogue.IIP_BASE_YEAR, "Use-based category", "Capital Goods", "", "index"
)


def month(year: int, number: int) -> date:
    return date(year, number, 1)


def months(first: date, count: int) -> list[date]:
    index = first.year * 12 + first.month - 1
    return [date((index + n) // 12, (index + n) % 12 + 1, 1) for n in range(count)]


def monthly_levels() -> dict[date, Decimal]:
    """A year at 100, then 9 months at 110 (10% growth) and 3 at 115 (15%)."""
    values = dict.fromkeys(months(month(2024, 10), 12), Decimal(100))
    later = months(month(2025, 10), 12)
    values |= dict.fromkeys(later[:9], Decimal(110))
    values |= dict.fromkeys(later[9:], Decimal(115))
    return values


def test_monthly_acceleration_is_3_month_minus_12_month_average_growth() -> None:
    measured = measure(MacroFrequency.MONTHLY, monthly_levels())

    assert measured.status == ActivityStatus.MEASURED
    assert measured.latest_period == month(2026, 9)
    assert (measured.recent_growth, measured.trailing_growth, measured.acceleration) == (
        Decimal("15"),
        Decimal("11.25"),
        Decimal("3.75"),
    )
    assert measured.recent_periods == 3
    assert [term.period for term in measured.terms] == months(month(2025, 10), 12)[::-1]
    newest = measured.terms[0]
    assert (newest.year_ago, newest.value, newest.year_ago_value) == (
        month(2025, 9),
        Decimal(115),
        Decimal(100),
    )


def test_quarterly_acceleration_uses_one_quarter_against_four() -> None:
    quarters = [month(2024, 4), month(2024, 7), month(2024, 10), month(2025, 1)]
    values = dict.fromkeys(quarters, Decimal(200))
    values |= {
        month(2025, 4): Decimal(208),
        month(2025, 7): Decimal(208),
        month(2025, 10): Decimal(208),
        month(2026, 1): Decimal(216),
    }

    measured = measure(MacroFrequency.QUARTERLY, values)

    assert measured.recent_periods == 1
    assert len(measured.terms) == 4
    assert (measured.recent_growth, measured.trailing_growth, measured.acceleration) == (
        Decimal(8),
        Decimal(5),
        Decimal(3),
    )


def test_results_are_rounded_to_4_places_once_after_the_arithmetic() -> None:
    values = dict.fromkeys(months(month(2024, 10), 12), Decimal(3))
    values |= dict.fromkeys(months(month(2025, 10), 12), Decimal(4))

    measured = measure(MacroFrequency.MONTHLY, values)

    assert (measured.recent_growth, measured.acceleration) == (Decimal("33.3333"), Decimal(0))
    assert measured.terms[0].growth > Decimal("33.3333")


def test_a_missing_month_in_either_year_means_no_value_and_names_the_month() -> None:
    values = monthly_levels()
    del values[month(2024, 12)]

    measured = measure(MacroFrequency.MONTHLY, values)

    assert measured.status == ActivityStatus.NOT_ENOUGH_DATA
    assert measured.detail is not None and "2024-12-01" in measured.detail
    assert measured.acceleration is None and measured.terms == ()
    assert measured.latest_period == month(2026, 9)


def test_growth_on_a_zero_level_is_undefined() -> None:
    values = monthly_levels()
    values[month(2025, 3)] = Decimal(0)

    measured = measure(MacroFrequency.MONTHLY, values)

    assert measured.status == ActivityStatus.NOT_ENOUGH_DATA
    assert measured.detail is not None and "2025-03-01" in measured.detail


def test_growth_on_the_smallest_storable_level_still_rounds() -> None:
    values = dict.fromkeys(months(month(2024, 10), 12), Decimal("0.0000000000000001"))
    values |= dict.fromkeys(months(month(2025, 10), 12), Decimal("9999999999999999"))

    measured = measure(MacroFrequency.MONTHLY, values)

    assert measured.acceleration == Decimal(0)
    assert measured.recent_growth == Decimal("9999999999999998999999999999999900")


def test_a_series_with_no_values_has_none() -> None:
    measured = measure(MacroFrequency.MONTHLY, {})
    assert (measured.status, measured.latest_period) == (ActivityStatus.NOT_ENOUGH_DATA, None)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW, step=timedelta(0))


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path, clock: FakeClock) -> Iterator[TestClient]:
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


def store_series(
    engine: Engine,
    spec: catalogue.SeriesSpec,
    values: Mapping[date, Decimal],
    *,
    known_from: datetime = NOW - timedelta(days=30),
) -> int:
    """The series and its values, as a macro job would have stored them."""
    with Session(engine) as session:
        series = session.scalar(
            select(MacroSeries).where(
                MacroSeries.source == spec.source, MacroSeries.code == spec.code
            )
        )
        if series is None:
            series = MacroSeries(
                source=spec.source,
                code=spec.code,
                name=spec.name,
                unit=spec.unit,
                frequency=spec.frequency,
                geography=spec.geography,
                year_start_month=spec.year_start_month,
            )
            session.add(series)
        artifact = RawArtifact(
            source=spec.source,
            name=f"GET {spec.code} {known_from.isoformat()}",
            sha256="0" * 64,
            content_type="application/json",
            size_bytes=0,
        )
        session.add(artifact)
        session.flush()
        session.add_all(
            MacroObservation(
                series_id=series.id,
                period_start=period,
                known_from=known_from,
                value=value,
                raw_artifact_id=artifact.id,
            )
            for period, value in values.items()
        )
        session.commit()
        return series.id


def sector(body: dict[str, Any], code: str) -> Any:
    (found,) = [item for item in body["sectors"] if item["sector_code"] == code]
    return found


def choose(client: TestClient, code: str, series_id: int, reason: str = "Machinery output") -> Any:
    return client.put(
        f"/api/sectors/{code}/activity-series", json={"series_id": series_id, "reason": reason}
    )


def audit_actions(engine: Engine) -> list[tuple[str, str | None]]:
    with Session(engine) as session:
        return [
            (row.action, row.entity_id)
            for row in session.scalars(select(AuditLog).order_by(AuditLog.id))
        ]


def test_before_any_choice_every_sector_skips_the_factor_and_shows_any_suggestion(
    client: TestClient,
) -> None:
    body = client.get("/api/sectors/activity").json()

    assert body["as_of"] == "2026-11-19T10:00:00+05:30"
    assert body["sectors"][0]["sector_code"] == "banks"
    assert {item["status"] for item in body["sectors"]} == {"no_series"}
    capital_goods = sector(body, "capital_goods")
    assert capital_goods["suggestion"]["series_code"] == CAPITAL_GOODS.code
    assert capital_goods["suggestion"]["series"] is None
    assert sector(body, "banks")["suggestion"] is None


def test_a_chosen_series_gives_its_acceleration_as_strings_and_is_audited(
    client: TestClient, clean_ops: Engine
) -> None:
    series_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())

    response = choose(client, "capital_goods", series_id)

    assert response.status_code == 200
    found = sector(response.json(), "capital_goods")
    assert found["status"] == "measured"
    assert found["choice"]["series"]["id"] == series_id
    assert found["choice"]["reason"] == "Machinery output"
    assert found["suggestion"]["series"]["id"] == series_id
    assert (found["recent_growth"], found["trailing_growth"], found["acceleration"]) == (
        "15.0000",
        "11.2500",
        "3.7500",
    )
    assert found["latest_period"] == "2026-09-01"
    assert found["terms"][0] == {
        "period": "2026-09-01",
        "value": "115.0000000000000000",
        "year_ago": "2025-09-01",
        "year_ago_value": "100.0000000000000000",
        "growth": "15.0000",
    }
    assert audit_actions(clean_ops) == [("set_sector_activity_series", "capital_goods")]


def test_the_same_choice_again_writes_nothing_and_a_new_reason_is_audited(
    client: TestClient, clean_ops: Engine
) -> None:
    series_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())
    choose(client, "capital_goods", series_id)

    assert choose(client, "capital_goods", series_id).status_code == 200
    assert choose(client, "capital_goods", series_id, "  Better reason ").status_code == 200

    found = sector(client.get("/api/sectors/activity").json(), "capital_goods")
    assert found["choice"]["reason"] == "Better reason"
    assert [action for action, _ in audit_actions(clean_ops)] == [
        "set_sector_activity_series",
        "set_sector_activity_series",
    ]


def test_values_are_those_known_at_the_moment_asked(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    series_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())
    # MOSPI revises September after now, then publishes October.
    store_series(
        clean_ops,
        CAPITAL_GOODS,
        {month(2026, 9): Decimal(125), month(2026, 10): Decimal(130)},
        known_from=NOW + timedelta(days=1),
    )
    choose(client, "capital_goods", series_id)

    now = sector(client.get("/api/sectors/activity").json(), "capital_goods")
    assert (now["latest_period"], now["acceleration"]) == ("2026-09-01", "3.7500")

    clock.now = NOW + timedelta(days=2)
    later = sector(client.get("/api/sectors/activity").json(), "capital_goods")
    assert later["latest_period"] == "2026-10-01"
    assert later["terms"][1]["value"] == "125.0000000000000000"
    assert (later["recent_growth"], later["trailing_growth"], later["acceleration"]) == (
        "19.3939",
        "12.7652",
        "6.6288",
    )


def test_a_quarterly_gva_series_can_be_chosen(client: TestClient, clean_ops: Engine) -> None:
    construction = catalogue.gva_series(5)
    quarters = [month(2024, 4), month(2024, 7), month(2024, 10), month(2025, 1)]
    values = dict.fromkeys(quarters, Decimal(200))
    values |= dict.fromkeys(
        [month(2025, 4), month(2025, 7), month(2025, 10), month(2026, 1)], Decimal(210)
    )
    series_id = store_series(clean_ops, construction, values)

    found = sector(choose(client, "construction", series_id).json(), "construction")

    assert found["choice"]["series"]["frequency"] == "quarterly"
    assert found["choice"]["series"]["year_start_month"] == 4
    assert (found["recent_periods"], found["acceleration"]) == (1, "0.0000")


def test_only_levels_of_india_real_output_can_be_chosen(
    client: TestClient, clean_ops: Engine
) -> None:
    growth = catalogue.iip_series(
        catalogue.IIP_BASE_YEAR, "Use-based category", "Capital Goods", "", "growth"
    )
    cpi = catalogue.cpi_series(catalogue.CPI_BASE_YEAR, "index")
    level_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())
    growth_id = store_series(clean_ops, growth, {month(2026, 9): Decimal(5)})
    cpi_id = store_series(clean_ops, cpi, {month(2026, 9): Decimal(104)})

    listed = client.get("/api/sectors/activity/series").json()["series"]
    assert [item["id"] for item in listed] == [level_id]

    for refused in (growth_id, cpi_id):
        response = choose(client, "capital_goods", refused)
        assert response.status_code == 422
        assert "not an activity series" in response.json()["detail"]
    assert audit_actions(clean_ops) == []


@pytest.mark.parametrize(
    ("code", "series_id", "reason", "expected"),
    [
        ("no_such_sector", None, "Reason", 404),
        ("capital_goods", 999_999, "Reason", 404),
        ("capital_goods", None, "   ", 422),
        ("capital_goods", None, "Line\nbreak", 422),
        ("capital_goods", None, "x" * 301, 422),
    ],
)
def test_refused_choices_change_nothing(
    client: TestClient,
    clean_ops: Engine,
    code: str,
    series_id: int | None,
    reason: str,
    expected: int,
) -> None:
    stored = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())

    response = choose(client, code, series_id or stored, reason)

    assert response.status_code == expected
    assert audit_actions(clean_ops) == []


def test_removing_the_choice_skips_the_factor_and_is_audited(
    client: TestClient, clean_ops: Engine
) -> None:
    series_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())
    choose(client, "capital_goods", series_id)

    response = client.delete("/api/sectors/capital_goods/activity-series")

    assert response.status_code == 200
    found = sector(response.json(), "capital_goods")
    assert (found["status"], found["choice"], found["acceleration"]) == ("no_series", None, None)
    assert audit_actions(clean_ops)[-1] == ("remove_sector_activity_series", "capital_goods")
    assert client.delete("/api/sectors/capital_goods/activity-series").status_code == 404


def test_every_suggestion_names_a_sector_and_an_activity_series_code() -> None:
    codes = {sector.code for sector in SECTORS}
    assert set(SUGGESTIONS) <= codes
    for suggestion in SUGGESTIONS.values():
        assert suggestion.series_code.startswith(("iip:", "nas:"))
        assert suggestion.series_code.endswith((":index", ":constant"))


def test_the_source_of_a_series_must_be_mospi(client: TestClient, clean_ops: Engine) -> None:
    lookalike = catalogue.SeriesSpec(
        source=Source.WORLD_BANK,
        code=CAPITAL_GOODS.code,
        name="Look-alike",
        unit=CAPITAL_GOODS.unit,
        frequency=MacroFrequency.MONTHLY,
        geography="IND",
    )
    series_id = store_series(clean_ops, lookalike, monthly_levels())

    assert choose(client, "capital_goods", series_id).status_code == 422


def test_a_revised_year_ago_value_changes_the_growth_once_known(
    client: TestClient, clean_ops: Engine
) -> None:
    series_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())
    store_series(
        clean_ops,
        CAPITAL_GOODS,
        {month(2025, 9): Decimal(115)},
        known_from=NOW - timedelta(days=1),
    )

    found = sector(choose(client, "capital_goods", series_id).json(), "capital_goods")

    assert found["terms"][0]["year_ago_value"] == "115.0000000000000000"
    assert found["terms"][0]["growth"] == "0.0000"


def test_a_series_whose_newest_month_is_too_old_is_stale_but_still_shown(
    client: TestClient, clean_ops: Engine, clock: FakeClock
) -> None:
    series_id = store_series(clean_ops, CAPITAL_GOODS, monthly_levels())
    choose(client, "capital_goods", series_id)

    # September is the newest month: still current on 31 Jan 2027 IST, stale from 1 Feb.
    clock.now = datetime(2027, 1, 31, 18, 0, tzinfo=UTC)
    assert sector(client.get("/api/sectors/activity").json(), "capital_goods")["status"] == (
        "measured"
    )
    clock.now = datetime(2027, 1, 31, 18, 30, tzinfo=UTC)
    stale = sector(client.get("/api/sectors/activity").json(), "capital_goods")

    assert stale["status"] == "stale"
    assert stale["acceleration"] == "3.7500"
    assert "2026-09-01" in stale["detail"] and "2026-10-01" in stale["detail"]
