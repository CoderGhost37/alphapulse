from datetime import date, timedelta
from decimal import Decimal

import pytest
from scoring_seed import NOW, add_activity_series, add_all_activity, add_themes
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.models import ResearchRun, SectorFactorValue, SectorScore
from alphapulse.models.enums import Factor, FactorRunStatus, ScaleRule, ThemeStatus, ValueStatus
from alphapulse.scoring.factors import ActivityInputs, TailwindInputs
from alphapulse.scoring.runs import (
    FactorWeights,
    RunNotFoundError,
    RunView,
    SectorView,
    TakeOutcome,
    ValueView,
    previous_run_id,
    run_view,
    runs,
    set_factor_weights,
    take_run,
)

TAILWIND = Factor.MACRO_TAILWIND
ACTIVITY = Factor.ACTIVITY_ACCELERATION
EQUAL = {factor.value: "1" for factor in Factor}
DEFAULTS = EQUAL | {"valuation": "0"}


def sector(view: RunView, code: str) -> SectorView:
    (found,) = [item for item in view.sectors if item.sector_code == code]
    return found


def value(view: RunView, code: str, factor: Factor) -> ValueView:
    (found,) = [item for item in sector(view, code).values if item.factor == factor]
    return found


def stored_rows(session: Session) -> tuple[int | None, ...]:
    return tuple(
        session.scalar(select(func.count()).select_from(table))
        for table in (ResearchRun, SectorFactorValue, SectorScore)
    )


def take(session: Session, minutes: int = 0) -> RunView:
    taken = take_run(session, now=NOW + timedelta(minutes=minutes))
    assert taken.outcome == TakeOutcome.TAKEN
    return run_view(session, taken.run_id, against=None)


def test_a_run_scores_both_factors_across_sectors_and_weighs_them_equally(
    session: Session,
) -> None:
    add_themes(session)
    add_all_activity(session)

    view = take(session)

    assert (view.summary.factors_total, view.summary.factors_built) == (7, 6)
    # Earnings, relative strength, valuation and breadth are built but have no statements or bars
    # here, so no sector has a value.
    assert [factor.status for factor in view.factors] == [
        FactorRunStatus.SCORED,
        FactorRunStatus.SCORED,
        FactorRunStatus.TOO_FEW,
        FactorRunStatus.TOO_FEW,
        FactorRunStatus.TOO_FEW,
        FactorRunStatus.TOO_FEW,
        FactorRunStatus.NOT_BUILT,
    ]
    tailwind, activity = view.factors[:2]
    assert (tailwind.scale_rule, tailwind.values_count) == (ScaleRule.MEAN_AD, 24)
    assert (activity.scale_rule, activity.values_count) == (ScaleRule.MAD, 6)
    assert [s.sector_code for s in view.sectors][:3] == ["banks", "nbfc", "insurance"]

    capital_goods = value(view, "capital_goods", TAILWIND)
    # Fourteen sectors at 0 make the MAD 0, so the scale is 1.253314 x 20/24.
    assert (capital_goods.raw, capital_goods.center, capital_goods.scale) == (
        Decimal(4),
        Decimal(0),
        Decimal("1.044428333333"),
    )
    assert (capital_goods.z, capital_goods.clipped_from) == (Decimal(3), Decimal("3.8298"))
    # Accelerations 6, 3, 1.5, 0, -1.5 and -3: median 0.75, MAD 2.25.
    accelerating = value(view, "capital_goods", ACTIVITY)
    assert (accelerating.raw, accelerating.center, accelerating.scale, accelerating.z) == (
        Decimal(6),
        Decimal("0.75"),
        Decimal("3.33585"),
        Decimal("1.5738"),
    )
    assert accelerating.clipped_from is None

    scores = {item.sector_code: item.composite for item in view.sectors}
    assert scores["capital_goods"] == Decimal("2.2869")
    assert scores["power"] == Decimal("1.3876")
    assert scores["textiles"] == Decimal("-0.5621")
    assert scores["healthcare"] == Decimal(0)


def test_a_sector_without_a_factor_others_have_is_partial_and_the_weights_rescale(
    session: Session,
) -> None:
    add_themes(session)
    add_all_activity(session)

    view = take(session)

    banks = sector(view, "banks")
    assert (banks.partial, banks.factors_used, banks.weight_used) == (True, 1, Decimal(1))
    assert banks.composite == Decimal("0.9575")
    missing = value(view, "banks", ACTIVITY)
    assert (missing.status, missing.raw, missing.z) == (ValueStatus.MISSING, None, None)
    assert missing.detail == "No series is chosen for this sector."
    assert not sector(view, "capital_goods").partial
    assert view.summary.sectors_partial == 24 - 6


def test_every_composite_is_exactly_the_sum_of_its_stored_contributions(
    session: Session,
) -> None:
    add_themes(session)
    add_all_activity(session)
    set_factor_weights(session, FactorWeights.parse(EQUAL | {"macro_tailwind": "3"}), now=NOW)

    view = take(session)

    for item in view.sectors:
        contributions = [v.contribution for v in item.values if v.contribution is not None]
        assert item.composite == sum(contributions, Decimal(0))
    assert sector(view, "capital_goods").composite == Decimal("2.6434")


def test_too_few_activity_values_leave_the_factor_without_a_z_and_no_sector_partial(
    session: Session,
) -> None:
    add_themes(session)
    for code in ("capital_goods", "autos"):
        add_activity_series(session, code, 14)

    view = take(session)

    assert view.factors[1].status == FactorRunStatus.TOO_FEW
    assert view.factors[1].values_count == 2
    unscored = value(view, "autos", ACTIVITY)
    assert (unscored.status, unscored.raw, unscored.z) == (ValueStatus.UNSCORED, Decimal(3), None)
    assert unscored.detail is not None and "needs 5" in unscored.detail
    assert view.summary.sectors_partial == 0
    assert sector(view, "autos").composite == Decimal("1.9149")


def test_a_stale_activity_series_is_shown_but_skipped(session: Session) -> None:
    add_themes(session)
    add_all_activity(session)
    add_activity_series(session, "realty", 30, latest=date(2026, 3, 1))

    view = take(session)

    stale = value(view, "realty", ACTIVITY)
    assert (stale.status, stale.raw, stale.z) == (ValueStatus.SKIPPED, Decimal(15), None)
    assert stale.detail is not None and "may have stopped" in stale.detail
    assert isinstance(stale.inputs, ActivityInputs)
    assert stale.inputs.latest_period == date(2026, 3, 1)
    assert view.factors[1].values_count == 6
    assert sector(view, "realty").partial


def test_a_stored_run_explains_itself_after_its_themes_change(session: Session) -> None:
    themes = add_themes(session)
    add_all_activity(session)
    first = take(session)

    themes["Capex cycle"].status = ThemeStatus.RETIRED
    themes["Rural recovery"].title = "Rural demand"
    session.flush()
    second = take(session, minutes=5)

    again = run_view(session, first.summary.id, against=None)
    assert again == first
    before = value(again, "power", TAILWIND)
    assert before.raw == Decimal(4)
    assert isinstance(before.inputs, TailwindInputs)
    assert [(t.title, t.counted_strength, t.exposure) for t in before.inputs.terms] == [
        ("Capex cycle", Decimal(2), 2)
    ]
    now = value(second, "power", TAILWIND)
    assert (now.raw, now.inputs) == (Decimal(0), TailwindInputs(()))


def test_comparing_runs_gives_each_change(session: Session) -> None:
    themes = add_themes(session)
    add_all_activity(session)
    first = take(session)
    themes["Capex cycle"].status = ThemeStatus.RETIRED
    session.flush()
    second = take(session, minutes=5)

    compared = run_view(session, second.summary.id, against=first.summary.id)

    assert compared.against == first.summary
    assert not compared.weights_changed
    power = sector(compared, "power")
    assert power.previous_composite == Decimal("1.3876")
    assert (power.composite, power.composite_change) == (Decimal("-0.1124"), Decimal("-1.5"))
    tailwind = value(compared, "power", TAILWIND)
    assert (tailwind.previous_raw, tailwind.previous_z) == (Decimal(4), Decimal(3))
    assert (tailwind.z, tailwind.z_change) == (Decimal(0), Decimal(-3))
    assert previous_run_id(session, second.summary.id) == first.summary.id
    assert previous_run_id(session, first.summary.id) is None


def test_taking_a_run_when_nothing_changed_returns_the_latest_and_writes_nothing(
    session: Session,
) -> None:
    themes = add_themes(session)
    add_all_activity(session)
    first = take_run(session, now=NOW)
    written = stored_rows(session)

    again = take_run(session, now=NOW + timedelta(hours=1))
    themes["Crude spike"].title = "Oil shock"
    session.flush()
    renamed = take_run(session, now=NOW + timedelta(hours=2))

    assert (again.outcome, again.run_id, again.rows_written) == (
        TakeOutcome.UNCHANGED,
        first.run_id,
        0,
    )
    assert (renamed.outcome, renamed.run_id) == (TakeOutcome.UNCHANGED, first.run_id)
    assert stored_rows(session) == written == (1, 144, 24)
    assert first.rows_written == 1 + 7 + 144 + 24


def test_each_run_records_the_weights_it_was_taken_with(session: Session) -> None:
    add_themes(session)
    add_all_activity(session)
    first = take(session)
    set_factor_weights(
        session, FactorWeights.parse(DEFAULTS | {"activity_acceleration": "0"}), now=NOW
    )

    second = take(session, minutes=5)
    compared = run_view(session, second.summary.id, against=first.summary.id)

    assert [f.weight for f in first.factors] == [
        Decimal(0) if f.factor == Factor.VALUATION else Decimal(1) for f in first.factors
    ]
    activity = compared.factors[1]
    assert (activity.weight, activity.previous_weight) == (Decimal(0), Decimal(1))
    assert compared.weights_changed
    capital_goods = sector(compared, "capital_goods")
    assert (capital_goods.composite, capital_goods.factors_used) == (Decimal(3), 1)
    assert value(compared, "capital_goods", ACTIVITY).contribution == Decimal(0)
    assert compared.summary.sectors_partial == 0


def test_runs_are_listed_newest_first_and_an_unknown_run_is_refused(session: Session) -> None:
    themes = add_themes(session)
    first = take(session)
    themes["Crude spike"].strength = -2
    session.flush()
    second = take(session, minutes=5)

    assert [summary.id for summary in runs(session)] == [second.summary.id, first.summary.id]
    assert not first.summary.by_schedule
    with pytest.raises(RunNotFoundError):
        run_view(session, 999_999, against=None)
    with pytest.raises(RunNotFoundError):
        run_view(session, first.summary.id, against=999_999)
