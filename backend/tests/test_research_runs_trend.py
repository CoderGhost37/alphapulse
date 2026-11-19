from datetime import datetime
from decimal import Decimal

import pytest
from scoring_seed import add_themes
from sqlalchemy import text
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import ResearchRun, Theme
from alphapulse.models.enums import Factor, ThemeStatus
from alphapulse.scoring.runs import (
    FactorWeights,
    RunRef,
    RunView,
    SectorView,
    TakeOutcome,
    Trend,
    TrendBase,
    run_view,
    set_factor_weights,
    take_run,
)

EQUAL = {factor.value: "1" for factor in Factor}
DEFAULTS = EQUAL | {"valuation": "0"}
NO_MONTH = "No run a month before."
NO_QUARTER = "No run three months before."


def ist(month: int, day: int, hour: int = 10, minute: int = 0, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=IST)


def take_at(session: Session, when: datetime, crude: int, themes: dict[str, Theme]) -> int:
    """Take a run with the crude theme at a strength no other run in the test uses, so the
    readings differ and a run is written.
    """
    themes["Crude spike"].strength = crude
    session.flush()
    taken = take_run(session, now=when)
    assert taken.outcome == TakeOutcome.TAKEN
    return taken.run_id


def view(session: Session, run_id: int) -> RunView:
    return run_view(session, run_id, against=None)


def sector(found: RunView, code: str) -> SectorView:
    (item,) = [item for item in found.sectors if item.sector_code == code]
    return item


def composite(session: Session, run_id: int, code: str) -> Decimal:
    value = sector(view(session, run_id), code).composite
    assert value is not None
    return value


def test_the_base_is_the_newest_run_by_the_ist_end_of_the_day_a_month_before(
    session: Session,
) -> None:
    # Stored times then read back in UTC, as on CI, whatever the local server's zone.
    session.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    themes = add_themes(session)
    take_at(session, ist(10, 19, 10), -2, themes)
    base = take_at(session, ist(10, 19, 23, 59, 59), -1, themes)
    take_at(session, ist(10, 20, 0), 0, themes)
    # 00:30 IST on 19 Nov is still 18 Nov in UTC, so a UTC day would pick an older base.
    now = take_at(session, ist(11, 19, 0, 30), 1, themes)

    found = view(session, now)

    assert found.trend_base_1m == TrendBase(1, RunRef(base, ist(10, 19, 23, 59, 59)), None)
    oil_gas = sector(found, "oil_gas")
    assert oil_gas.composite is not None
    assert oil_gas.trend_1m == Trend(oil_gas.composite - composite(session, base, "oil_gas"), None)
    assert oil_gas.trend_1m.value is not None and oil_gas.trend_1m.value > 0


def test_a_run_a_day_after_the_month_is_no_base(session: Session) -> None:
    themes = add_themes(session)
    take_at(session, ist(10, 20, 10), -2, themes)
    now = take_at(session, ist(11, 19, 10), -1, themes)

    found = view(session, now)

    assert found.trend_base_1m == TrendBase(1, None, NO_MONTH)
    assert found.trend_base_3m == TrendBase(3, None, NO_QUARTER)
    assert {(item.trend_1m, item.trend_3m) for item in found.sectors} == {
        (Trend(None, NO_MONTH), Trend(None, NO_QUARTER))
    }


def test_the_three_month_base_is_found_the_same_way(session: Session) -> None:
    themes = add_themes(session)
    quarter = take_at(session, ist(8, 19, 10), -2, themes)
    take_at(session, ist(8, 20, 10), 0, themes)
    month = take_at(session, ist(10, 19, 10), 2, themes)
    now = take_at(session, ist(11, 19, 10), 1, themes)

    found = view(session, now)

    assert found.trend_base_3m == TrendBase(3, RunRef(quarter, ist(8, 19, 10)), None)
    assert found.trend_base_1m == TrendBase(1, RunRef(month, ist(10, 19, 10)), None)
    oil_gas = sector(found, "oil_gas")
    assert oil_gas.composite is not None
    assert oil_gas.trend_3m == Trend(
        oil_gas.composite - composite(session, quarter, "oil_gas"), None
    )
    assert oil_gas.trend_1m == Trend(oil_gas.composite - composite(session, month, "oil_gas"), None)
    assert oil_gas.trend_3m.value is not None and oil_gas.trend_3m.value > 0
    assert oil_gas.trend_1m.value is not None and oil_gas.trend_1m.value < 0


@pytest.mark.parametrize(
    ("weights", "detail"),
    [
        ({"activity_acceleration": "0"}, "The runs weigh different factors."),
        ({"macro_tailwind": "2"}, "The runs give the factors different weights."),
        ({"foreign_flows": "3"}, None),
    ],
)
def test_runs_that_weigh_other_built_factors_or_weights_give_no_trend(
    session: Session, weights: dict[str, str], detail: str | None
) -> None:
    themes = add_themes(session)
    base = take_at(session, ist(10, 19, 10), -1, themes)
    set_factor_weights(session, FactorWeights.parse(DEFAULTS | weights), now=ist(11, 1))
    now = take_at(session, ist(11, 19, 10), -1, themes)

    found = view(session, now)

    assert found.trend_base_1m == TrendBase(1, RunRef(base, ist(10, 19, 10)), detail)
    trend = sector(found, "power").trend_1m
    if detail is None:
        assert trend.value is not None
    else:
        assert trend == Trend(None, detail)


def test_runs_under_other_scoring_rules_give_no_trend(session: Session) -> None:
    themes = add_themes(session)
    base = take_at(session, ist(10, 19, 10), -2, themes)
    now = take_at(session, ist(11, 19, 10), -1, themes)
    stored = session.get(ResearchRun, base)
    assert stored is not None
    stored.method = "sector-z/0"
    session.flush()

    found = view(session, now)

    detail = "The runs use different scoring rules."
    assert found.trend_base_1m == TrendBase(1, RunRef(base, ist(10, 19, 10)), detail)
    assert sector(found, "power").trend_1m == Trend(None, detail)


def test_runs_that_read_a_factor_by_other_methods_give_no_trend(session: Session) -> None:
    themes = add_themes(session)
    base = take_at(session, ist(10, 19, 10), -2, themes)
    now = take_at(session, ist(11, 19, 10), -1, themes)
    session.execute(
        text(
            "UPDATE sector_factor_value SET inputs = jsonb_set(inputs, '{method}', '\"ttm/1\"') "
            "WHERE run_id = :run AND factor = 'earnings_momentum'"
        ),
        {"run": base},
    )

    found = view(session, now)

    detail = "The runs read a factor by different methods."
    assert found.trend_base_1m == TrendBase(1, RunRef(base, ist(10, 19, 10)), detail)
    assert sector(found, "power").trend_1m == Trend(None, detail)


@pytest.mark.parametrize(
    ("retired_in", "detail"),
    [("base", "No composite in the earlier run."), ("now", "No composite in this run.")],
)
def test_a_sector_without_a_composite_in_either_run_has_no_trend(
    session: Session, retired_in: str, detail: str
) -> None:
    themes = add_themes(session)

    def take(when: datetime, retired: bool) -> int:
        # With every theme retired each sector's tailwind is 0, so no sector stands out.
        for theme in themes.values():
            theme.status = ThemeStatus.RETIRED if retired else ThemeStatus.ACTIVE
        session.flush()
        taken = take_run(session, now=when)
        assert taken.outcome == TakeOutcome.TAKEN
        return taken.run_id

    take(ist(10, 19, 10), retired_in == "base")
    now = take(ist(11, 19, 10), retired_in == "now")

    found = view(session, now)

    assert found.trend_base_1m.detail is None
    assert {item.trend_1m for item in found.sectors} == {Trend(None, detail)}
