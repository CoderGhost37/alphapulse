from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

from alphapulse.companies.eps_basis import Disputed, EpsBasis, ShareAction, one_basis
from alphapulse.models.enums import ListedAction, PerShareLine

BASIC, DILUTED = PerShareLine.EPS_BASIC, PerShareLine.EPS_DILUTED
Y0, Y1, Y2, Y3 = (date(year, 3, 1) for year in (2026, 2025, 2024, 2023))
YEARS = (Y3, Y2, Y1, Y0)


def bonus(ex_date: date, new: int, held: int) -> ShareAction:
    return ShareAction(ListedAction.BONUS, ex_date, held, new)


def split(ex_date: date, held: int, after: int) -> ShareAction:
    return ShareAction(ListedAction.SPLIT, ex_date, held, after)


def basis(
    eps: Sequence[str], profit: Sequence[str], actions: Sequence[ShareAction] = ()
) -> EpsBasis:
    """Basic and diluted EPS the same, and profit after tax, for Y-3 to Y."""
    per_share = {
        (month, line): Decimal(value)
        for month, value in zip(YEARS, eps, strict=True)
        for line in (BASIC, DILUTED)
    }
    return one_basis(per_share, dict(zip(YEARS, map(Decimal, profit), strict=True)), actions)


def basic(found: EpsBasis) -> Mapping[date, Decimal]:
    return {month: found.per_share[month, BASIC] for month in YEARS}


# HDFC AMC as Upstox sent it on 20 Nov 2026: the 1:1 bonus (ex 26 Nov 2025) is in Mar 2026 only.
HDFCAMC_EPS = ("66.72", "91.00", "115.16", "66.77")
HDFCAMC_PROFIT = ("1423.37", "1942.69", "2460.19", "2858.06")
HDFCAMC_BONUS = bonus(date(2025, 11, 26), 1, 1)


def test_a_bonus_halves_every_year_before_the_one_that_shows_it() -> None:
    found = basis(HDFCAMC_EPS, HDFCAMC_PROFIT, [HDFCAMC_BONUS])

    assert basic(found) == {
        Y3: Decimal("33.36"),
        Y2: Decimal("45.5"),
        Y1: Decimal("57.58"),
        Y0: Decimal("66.77"),
    }
    assert found.per_share[Y3, DILUTED] == Decimal("33.36")
    assert found.problem(Y3, Y0) is None
    assert found.note(Y3, Y0) == "Adjusted for 1:1 bonus, ex-date 26 Nov 2025"


def test_a_year_upstox_already_restated_is_left_as_sent() -> None:
    # Kotak Mahindra Bank: the 5-for-1 split (ex 14 Jan 2026) is already in Mar 2025.
    found = basis(
        ("74.96", "91.45", "22.26", "19.40"),
        ("14780.44", "17976.83", "21945.74", "19180.63"),
        [split(date(2026, 1, 14), 1, 5)],
    )

    assert basic(found) == {
        Y3: Decimal("14.992"),
        Y2: Decimal("18.29"),
        Y1: Decimal("22.26"),
        Y0: Decimal("19.40"),
    }
    assert found.note(Y3, Y0) == "Adjusted for 5-for-1 split, ex-date 14 Jan 2026"
    assert found.note(Y1, Y0) is None


def test_a_bonus_and_a_split_on_one_day_are_placed_together() -> None:
    both = [bonus(date(2025, 6, 16), 4, 1), split(date(2025, 6, 16), 1, 2)]
    found = basis(("100", "110", "12", "13"), ("1000", "1100", "1200", "1300"), both)

    assert basic(found) == {Y3: Decimal(10), Y2: Decimal(11), Y1: Decimal(12), Y0: Decimal(13)}
    assert found.problem(Y3, Y0) is None
    assert found.note(Y3, Y0) == (
        "Adjusted for 4:1 bonus, ex-date 16 Jun 2025, 2-for-1 split, ex-date 16 Jun 2025"
    )


def test_an_action_after_the_newest_filing_changes_nothing() -> None:
    # ZF Commercial Vehicle: a 5:1 bonus on 24 Jun 2026, after every stored year's filing.
    eps = ("167.48", "214.28", "242.90", "272.65")
    found = basis(eps, ("317.67", "406.45", "460.73", "517.15"), [bonus(date(2026, 6, 24), 5, 1)])

    assert basic(found) == dict(zip(YEARS, map(Decimal, eps), strict=True))
    assert (found.adjustments, found.problem(Y3, Y0), found.note(Y3, Y0)) == ((), None, None)


def test_a_jump_no_stored_action_explains_is_a_break_not_a_guess() -> None:
    # HDFC Bank: its Aug 2025 bonus is older than the 12 months Upstox lists.
    eps = ("80", "90.42", "46.41", "50")
    found = basis(eps, ("60000", "65447", "73440", "79000"))

    assert basic(found) == dict(zip(YEARS, map(Decimal, eps), strict=True))
    assert found.problem(Y3, Y0) == (
        "implied shares (profit after tax ÷ basic EPS) rise 2.19 times from Mar 2024 to "
        "Mar 2025, as a bonus or split would, and no stored bonus or split explains it"
    )
    assert found.problem(Y1, Y0) is None


def test_an_action_that_must_fall_in_the_stored_years_but_shows_nowhere_is_a_break() -> None:
    # Authum: a 4:1 bonus between the Mar 2025 and Mar 2026 results, but implied shares grow
    # 1.84 times, not 5.
    found = basis(
        ("253.41", "252.35", "249.72", "61.61"),
        ("4304.03", "4284.83", "4241.41", "1929.35"),
        [bonus(date(2026, 1, 13), 4, 1)],
    )

    assert found.adjustments == ()
    assert found.problem(Y3, Y0) == (
        "the 4:1 bonus, ex-date 13 Jan 2026 falls between Mar 2023 and Mar 2026, but no year's "
        "implied shares rise by its ratio, so it cannot be placed"
    )


def test_an_old_rise_is_not_taken_for_an_action_after_that_years_filing() -> None:
    # Anand Rathi: a 1:1 bonus on 3 Jun 2026, after the Mar 2026 results were due, and an older
    # bonus Upstox no longer lists doubling implied shares from Mar 2023 to Mar 2024.
    found = basis(
        ("40.46", "27.05", "36.17", "47.84"),
        ("168.60", "225.82", "300.79", "397.17"),
        [bonus(date(2026, 6, 3), 1, 1)],
    )

    assert found.adjustments == ()
    assert "rise 2.00 times from Mar 2023 to Mar 2024" in str(found.problem(Y3, Y0))
    assert found.problem(Y2, Y0) is None


def test_an_action_that_could_fall_in_two_years_is_not_placed() -> None:
    found = basis(
        ("40", "40", "20", "10"), ("100", "100", "100", "100"), [bonus(date(2026, 1, 5), 1, 1)]
    )

    assert found.adjustments == ()
    assert found.problem(Y3, Y1) == (
        "the 1:1 bonus, ex-date 5 Jan 2026 could fall in more than one year, so it cannot be placed"
    )


def test_a_year_without_positive_profit_cannot_be_checked() -> None:
    found = basis(("10", "11", "12", "13"), ("-5", "110", "120", "130"))

    assert found.problem(Y3, Y0) == (
        "the share basis of Mar 2023's EPS cannot be checked: profit after tax or basic EPS is "
        "not positive"
    )
    assert found.problem(Y2, Y0) is None


def test_a_disputed_action_is_a_break_where_it_could_fall() -> None:
    dispute = Disputed((date(2025, 11, 26),), "Upstox and a file disagree")

    found = one_basis(
        {
            (month, line): Decimal(value)
            for month, value in zip(YEARS, HDFCAMC_EPS, strict=True)
            for line in (BASIC, DILUTED)
        },
        dict(zip(YEARS, map(Decimal, HDFCAMC_PROFIT), strict=True)),
        [],
        [dispute],
    )

    # Its ex-date is after Mar 2024 ended and before the Mar 2025 and Mar 2026 filings.
    assert found.problem(Y3, Y0) == "Upstox and a file disagree"
    assert found.problem(Y1, Y0) == "Upstox and a file disagree"
    assert found.problem(Y3, Y2) is None


def test_a_disputed_action_before_every_stored_year_changes_nothing() -> None:
    dispute = Disputed((date(2019, 6, 1),), "Upstox and a file disagree")
    per_share = {(month, BASIC): Decimal(10) for month in YEARS}

    found = one_basis(per_share, dict.fromkeys(YEARS, Decimal(100)), [], [dispute])

    assert found.problem(Y3, Y0) is None
