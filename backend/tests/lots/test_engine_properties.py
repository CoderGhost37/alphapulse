"""Invariants of `replay` over seeded random ledgers that never sell more than is held."""

import random
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

import pytest

from alphapulse.lots.engine import (
    Acquisition,
    ActionId,
    Bonus,
    Disposal,
    Event,
    LotBook,
    Split,
    TransactionId,
    replay,
)

SEEDS = range(200)


def random_ledger(seed: int, *, actions: bool, whole: bool) -> list[Event]:
    """Even ids only, so a test can slot a new transaction right after any existing one."""
    rng = random.Random(seed)  # noqa: S311
    step = Decimal(1) if whole else Decimal("0.001")
    day = date(2018, 1, 1)
    held = Decimal(0)
    events: list[Event] = []
    for n in range(2, 2 * rng.randrange(3, 60), 2):
        day += timedelta(days=rng.randrange(0, 20))
        roll = rng.random()
        if roll < 0.5 or held == 0:
            quantity = rng.randrange(1, 200_000 if not whole else 200) * step
            price = Decimal(rng.randrange(100, 500_000)) / 100
            fees = Decimal(rng.randrange(0, 5_000)) / 100
            amount = round(quantity * price, 2)
            events.append(Acquisition(TransactionId(n), day, quantity, amount, fees))
            held += quantity
        elif actions and roll < 0.62:
            day += timedelta(days=1)
            ratio_to = rng.choice([1, 2, 5, 10])
            if rng.random() < 0.5:
                events.append(Split(ActionId(n), day, ratio_from=1, ratio_to=ratio_to))
                held *= ratio_to
            else:
                allotted_on = day + timedelta(days=rng.randrange(0, 4))
                events.append(Bonus(ActionId(n), day, allotted_on, ratio_from=1, ratio_to=ratio_to))
        else:
            quantity = rng.randrange(1, int(held / step) + 1) * step
            price = Decimal(rng.randrange(100, 500_000)) / 100
            fees = Decimal(rng.randrange(0, 5_000)) / 100
            amount = round(quantity * price, 2)
            events.append(Disposal(TransactionId(n), day, quantity, amount, fees))
            held -= quantity
    return events


def ledgers(*, actions: bool, whole: bool) -> list[list[Event]]:
    return [random_ledger(seed, actions=actions, whole=whole) for seed in SEEDS]


ALL_LEDGERS = [
    *ledgers(actions=True, whole=True),
    *ledgers(actions=True, whole=False),
    *ledgers(actions=False, whole=False),
]
REPLAYED = [(events, replay(events)) for events in ALL_LEDGERS]


def acquisitions(events: list[Event]) -> list[Acquisition]:
    return [event for event in events if isinstance(event, Acquisition)]


def disposals(events: list[Event]) -> list[Disposal]:
    return [event for event in events if isinstance(event, Disposal)]


def gain_per_sale(book: LotBook) -> dict[TransactionId, Decimal]:
    gains: dict[TransactionId, Decimal] = defaultdict(Decimal)
    for match in book.matches:
        gains[match.sale] += match.proceeds - match.cost
    return dict(gains)


def test_generated_ledgers_are_clean_and_lots_stay_in_range() -> None:
    for _, book in REPLAYED:
        assert book.issues == ()
        for lot in book.lots:
            assert 0 <= lot.remaining_quantity <= lot.original_quantity
            assert 0 <= lot.remaining_cost <= lot.cost
            assert 0 <= lot.remaining_fees <= lot.fees
        assert all(match.quantity > 0 for match in book.matches)


def test_each_sale_is_fully_matched_and_its_amounts_fully_shared() -> None:
    for events, book in REPLAYED:
        for sale in disposals(events):
            parts = [match for match in book.matches if match.sale == sale.id]
            assert sum(match.quantity for match in parts) == sale.quantity
            assert sum(match.proceeds for match in parts) == sale.amount
            assert sum(match.sale_fees for match in parts) == sale.fees
            assert all(match.acquired_on <= match.sold_on == sale.on for match in parts)


def test_cost_and_fees_are_conserved_to_the_last_unit() -> None:
    for events, book in REPLAYED:
        bought = acquisitions(events)
        sold_cost = sum(match.cost for match in book.matches)
        held_cost = sum(lot.remaining_cost for lot in book.lots)
        assert sold_cost + held_cost == sum(event.amount for event in bought)
        sold_fees = sum(match.acquisition_fees for match in book.matches)
        held_fees = sum(lot.remaining_fees for lot in book.lots)
        assert sold_fees + held_fees == sum(event.fees for event in bought)


def test_without_corporate_actions_units_held_are_units_bought_minus_sold() -> None:
    for events in ledgers(actions=False, whole=False):
        book = replay(events)
        bought = sum(event.quantity for event in acquisitions(events))
        sold = sum(event.quantity for event in disposals(events))
        assert sum(lot.remaining_quantity for lot in book.lots) == bought - sold


def test_replay_ignores_input_order() -> None:
    rng = random.Random(5)  # noqa: S311
    for events, book in REPLAYED:
        shuffled = list(events)
        rng.shuffle(shuffled)
        assert replay(shuffled) == book


@pytest.mark.parametrize("seed", range(100))
def test_splitting_a_buy_into_two_at_the_same_price_keeps_every_gain(seed: int) -> None:
    rng = random.Random(seed)  # noqa: S311
    events = random_ledger(seed, actions=True, whole=True)
    splittable = [event for event in acquisitions(events) if event.quantity >= 2]
    assert splittable
    whole = rng.choice(splittable)
    first = Decimal(rng.randrange(1, int(whole.quantity)))
    unit_price = whole.amount / whole.quantity
    halves = [
        Acquisition(whole.id, whole.on, first, first * unit_price, whole.fees),
        Acquisition(
            TransactionId(whole.id + 1),
            whole.on,
            whole.quantity - first,
            whole.amount - first * unit_price,
        ),
    ]
    rebuilt = [event for event in events if event is not whole] + halves

    assert gain_per_sale(replay(rebuilt)) == gain_per_sale(replay(events))
