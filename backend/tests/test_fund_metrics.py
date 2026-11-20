"""The `fund_metrics` job against Postgres: rolling returns on step NAV series worked by hand,
category medians, schemes that stopped, and recomputing only what changed.

Each scheme's NAV is 100 x (1 + r)^k on the weekdays of year 2019 + k, so every window that
has both ends returns exactly r a year, whatever its length. Each r has a power that fits the
8 places a NAV is stored to, so no rounding moves it.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine, insert, select
from sqlalchemy.orm import Session

from alphapulse.funds.metrics import compute_metrics
from alphapulse.models import FundMetricSnapshot, NavSnapshot, Scheme
from alphapulse.models.enums import SchemePlan

NOW = datetime(2026, 11, 20, 19, 0, tzinfo=UTC)
AS_OF = date(2026, 11, 20)
CATEGORY = "Equity Scheme - Flexi Cap Fund"


def add_scheme(
    session: Session,
    code: int,
    rate: str,
    *,
    option: str = "Growth",
    plan: SchemePlan = SchemePlan.DIRECT,
    category: str = CATEGORY,
    last: date = AS_OF,
    skip: tuple[date, date] | None = None,
) -> int:
    scheme = Scheme(
        amfi_code=code,
        name=f"Scheme {code}",
        plan=plan,
        option=option,
        amc="AMC",
        category=category,
    )
    session.add(scheme)
    session.flush()
    rows = []
    day = date(2019, 1, 1)
    while day <= last:
        if day.weekday() < 5 and not (skip and skip[0] <= day <= skip[1]):
            nav = 100 * (1 + Decimal(rate)) ** (day.year - 2019)
            rows.append({"scheme_id": scheme.id, "nav_date": day, "nav": nav})
        day += timedelta(days=1)
    session.execute(insert(NavSnapshot), rows)
    return scheme.id


def snapshots(session: Session, scheme_id: int) -> dict[int, FundMetricSnapshot]:
    rows = session.scalars(
        select(FundMetricSnapshot).where(FundMetricSnapshot.scheme_id == scheme_id)
    )
    return {row.horizon_years: row for row in rows}


@pytest.fixture
def peers(clean_ops: Engine) -> dict[str, int]:
    with Session(clean_ops) as session:
        ids = {
            "slow": add_scheme(session, 1, "0.1"),
            "middle": add_scheme(session, 2, "0.2"),
            # AMFI's other spelling of the same category.
            "fast": add_scheme(session, 3, "0.5", category="Equity Schemes - Flexi Cap Fund"),
            # Its NAV drops at each payout, so it never sets the category median.
            "payout": add_scheme(session, 4, "1", option="IDCW"),
            # The same category in the other plan is another group.
            "regular": add_scheme(session, 5, "0.50", plan=SchemePlan.REGULAR),
            "stopped": add_scheme(session, 6, "0.2", last=date(2026, 9, 30)),
        }
        session.commit()
    return ids


def test_each_horizon_holds_the_rate_its_navs_were_built_with(
    clean_ops: Engine, peers: dict[str, int]
) -> None:
    with Session(clean_ops) as session:
        run = compute_metrics(session, NOW)
        session.commit()
        rows = snapshots(session, peers["middle"])

    assert (run.live, run.stopped, run.computed) == (5, 1, 5)
    assert set(rows) == {1, 3, 5}
    for row in rows.values():
        assert row.as_of == AS_OF
        assert (row.median, row.p10, row.p90) == (Decimal("0.2"),) * 3
        assert row.point_return == Decimal("0.2")
    # 20 Nov 2021 was a Saturday.
    assert [rows[years].point_start for years in (1, 3, 5)] == [
        date(2025, 11, 20),
        date(2023, 11, 20),
        date(2021, 11, 19),
    ]
    # A window needs a start from 1 Jan 2019, so 3-year windows end from Jan 2022 and 5-year
    # windows from Jan 2024, both to Oct 2026.
    assert [rows[years].window_count for years in (1, 3, 5)] == [60, 58, 34]
    assert rows[5].windows[0] == {
        "month_end": "2024-01-31",
        "start": "2019-01-31",
        "end": "2024-01-31",
        "cagr": "0.200000000000",
        "median": "0.200000000000",
    }


def test_the_category_median_leaves_out_payout_options_and_other_plans(
    clean_ops: Engine, peers: dict[str, int]
) -> None:
    with Session(clean_ops) as session:
        compute_metrics(session, NOW)
        session.commit()
        fast, middle, slow = (
            snapshots(session, peers[name])[3] for name in ("fast", "middle", "slow")
        )
        payout = snapshots(session, peers["payout"])[3]
        regular = snapshots(session, peers["regular"])[3]

    assert {entry["median"] for entry in fast.windows} == {"0.200000000000"}
    assert (fast.benchmarked, fast.beats) == (58, 58)
    # Equal to the median is not beating it.
    assert (middle.benchmarked, middle.beats) == (58, 0)
    assert (slow.benchmarked, slow.beats) == (58, 0)
    # Compared, though it never sets the median.
    assert (payout.benchmarked, payout.beats) == (58, 58)
    # Alone in its plan, so it has no peers to compare with.
    assert (regular.benchmarked, regular.beats) == (0, 0)


def test_a_scheme_whose_nav_stopped_is_skipped_and_its_snapshot_removed(
    clean_ops: Engine, peers: dict[str, int]
) -> None:
    with Session(clean_ops) as session:
        session.add(
            FundMetricSnapshot(
                scheme_id=peers["stopped"],
                horizon_years=1,
                as_of=date(2026, 9, 30),
                computed_at=NOW,
                navs=1,
                nav_sum=Decimal(1),
                window_count=0,
                benchmarked=0,
                beats=0,
                windows=[],
            )
        )
        session.commit()
        run = compute_metrics(session, NOW)
        session.commit()

        assert run.removed == 1
        assert snapshots(session, peers["stopped"]) == {}


def test_a_gap_drops_the_windows_that_read_it(clean_ops: Engine) -> None:
    with Session(clean_ops) as session:
        scheme_id = add_scheme(session, 7, "0.10", skip=(date(2024, 6, 1), date(2024, 6, 30)))
        compute_metrics(session, NOW)
        ends = [entry["month_end"] for entry in snapshots(session, scheme_id)[1].windows]

    # June 2024 ends in the gap and June 2025 starts in it.
    assert "2024-06-30" not in ends
    assert "2025-06-30" not in ends
    assert len(ends) == 58


def test_a_rerun_with_no_new_navs_writes_nothing(clean_ops: Engine, peers: dict[str, int]) -> None:
    with Session(clean_ops) as session:
        compute_metrics(session, NOW)
        session.commit()
        run = compute_metrics(session, NOW)

    assert (run.computed, run.removed, run.benchmarked, run.rows_changed) == (0, 0, 0, 0)


def test_only_a_scheme_with_a_new_nav_is_worked_again(
    clean_ops: Engine, peers: dict[str, int]
) -> None:
    with Session(clean_ops) as session:
        compute_metrics(session, NOW)
        session.commit()
        session.execute(
            insert(NavSnapshot),
            [{"scheme_id": peers["fast"], "nav_date": date(2026, 11, 23), "nav": Decimal(300)}],
        )
        session.commit()

        run = compute_metrics(session, NOW)
        session.commit()
        fast = snapshots(session, peers["fast"])[1]
        middle = snapshots(session, peers["middle"])[1]

    assert run.computed == 1
    assert fast.as_of == date(2026, 11, 23)
    assert middle.as_of == AS_OF
