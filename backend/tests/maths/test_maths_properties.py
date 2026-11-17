import copy
import itertools
import random
from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction

from maths_fixtures import ROUNDS, seeded

from alphapulse.maths import (
    Bar,
    Cross,
    atr,
    atr_start,
    atr_step,
    crossovers,
    ema,
    ema_start,
    ema_step,
    macd,
    macd_start,
    macd_step,
    rolling_high,
    rolling_low,
    rsi,
    rsi_start,
    rsi_step,
    sma,
    sma_start,
    sma_step,
    volume_spike,
)


def random_walk(rng: random.Random, n: int, jumpy: bool = False) -> list[Decimal]:
    price = Decimal(rng.randint(50, 500))
    out = []
    for _ in range(n):
        step = rng.randint(-300, 300) if jumpy else rng.randint(-40, 40)
        price = max(Decimal("1.00"), price + Decimal(step) / 100)
        out.append(price)
    return out


def random_bars(rng: random.Random, n: int) -> list[Bar]:
    bars = []
    for close in random_walk(rng, n):
        high = close + Decimal(rng.randint(0, 200)) / 100
        low = max(Decimal("0.5"), close - Decimal(rng.randint(0, 200)) / 100)
        bars.append(Bar(high, low, close))
    return bars


def test_stepping_one_bar_at_a_time_from_a_copied_state_equals_the_batch() -> None:
    rng = seeded(7)
    for _ in range(ROUNDS):
        n = rng.randint(1, 120)
        cut = rng.randint(0, n)
        closes = random_walk(rng, n, jumpy=rng.random() < 0.3)
        bars = random_bars(rng, n)

        def resumed[S, X, R](
            step: Callable[[S, X], tuple[S, R]], start: S, items: list[X], cut: int = cut
        ) -> list[R]:
            state, out = start, []
            for i, item in enumerate(items):
                if i == cut:
                    state = copy.deepcopy(state)
                state, reading = step(state, item)
                out.append(reading)
            return out

        period = rng.randint(1, 30)
        assert resumed(sma_step, sma_start(period), closes) == sma(closes, period)
        assert resumed(ema_step, ema_start(period), closes) == ema(closes, period)
        assert resumed(rsi_step, rsi_start(period), closes) == rsi(closes, period)
        assert resumed(atr_step, atr_start(period), bars) == atr(bars, period)
        fast, slow, signal = rng.randint(2, 8), rng.randint(9, 20), rng.randint(2, 9)
        assert resumed(macd_step, macd_start(fast, slow, signal), closes) == macd(
            closes, fast, slow, signal
        )


def test_sma_and_ema_match_an_independent_fraction_oracle() -> None:
    rng = seeded(11)
    for _ in range(ROUNDS):
        n = rng.randint(1, 80)
        period = rng.randint(1, 25)
        closes = random_walk(rng, n)
        k = Fraction(2, period + 1)
        ema_expected: list[Fraction | None] = []
        for i in range(n):
            if i + 1 < period:
                ema_expected.append(None)
            elif i + 1 == period:
                ema_expected.append(
                    sum((Fraction(c) for c in closes[:period]), Fraction(0)) / period
                )
            else:
                previous = ema_expected[-1]
                assert previous is not None
                ema_expected.append(previous + k * (Fraction(closes[i]) - previous))
        for got, want in zip(ema(closes, period), ema_expected, strict=True):
            assert (got.value is None) == (want is None)
            if got.value is not None and want is not None:
                assert abs(Fraction(got.value) - want) < Fraction(1, 10**20)
        for i, reading in enumerate(sma(closes, period)):
            if i + 1 < period:
                assert reading.value is None
            else:
                window = sum((Fraction(c) for c in closes[i + 1 - period : i + 1]), Fraction(0))
                assert reading.value is not None
                assert abs(Fraction(reading.value) - window / period) < Fraction(1, 10**20)


def test_sma_of_a_constant_is_the_constant() -> None:
    rng = seeded(3)
    for _ in range(ROUNDS):
        c = Decimal(rng.randint(1, 10**6)) / 100
        period = rng.randint(1, 40)
        readings = sma([c] * rng.randint(1, 100), period)
        assert all(r.value in (None, c) for r in readings)
        assert [r.value is None for r in readings] == [i + 1 < period for i in range(len(readings))]


def test_ema_of_equal_inputs_is_that_input() -> None:
    rng = seeded(5)
    for _ in range(ROUNDS):
        c = Decimal(rng.randint(1, 10**6)) / 100
        period = rng.randint(1, 40)
        readings = ema([c] * rng.randint(1, 100), period)
        assert all(r.value in (None, c) for r in readings)


def test_rsi_stays_between_0_and_100() -> None:
    rng = seeded(13)
    for _ in range(ROUNDS):
        closes = random_walk(rng, rng.randint(1, 150), jumpy=rng.random() < 0.5)
        for reading in rsi(closes, rng.randint(1, 30)):
            assert reading.value is None or 0 <= reading.value <= 100


def test_crossover_count_equals_the_sign_changes_of_the_difference() -> None:
    rng = seeded(17)
    for _ in range(ROUNDS):
        n = rng.randint(1, 120)
        a = [Decimal(rng.randint(0, 4)) for _ in range(n)]
        b = [Decimal(rng.randint(0, 4)) for _ in range(n)]
        signs = [(x > y) - (x < y) for x, y in zip(a, b, strict=True)]
        nonzero = [s for s in signs if s]
        changes = sum(p != q for p, q in itertools.pairwise(nonzero))
        fired = [c for c in crossovers(a, b) if c is not None]
        assert len(fired) == changes
        directions = [
            Cross.UP if q > p else Cross.DOWN for p, q in itertools.pairwise(nonzero) if p != q
        ]
        assert fired == directions


def test_rolling_extremes_and_volume_spike_match_a_naive_window() -> None:
    rng = seeded(19)
    for _ in range(ROUNDS):
        values = random_walk(rng, rng.randint(1, 100))
        window = rng.randint(1, 30)
        for i, (hi, lo) in enumerate(
            zip(rolling_high(values, window), rolling_low(values, window), strict=True)
        ):
            if i + 1 < window:
                assert hi.value is None and lo.value is None
            else:
                chunk = values[i + 1 - window : i + 1]
                assert hi.value == max(chunk) and lo.value == min(chunk)
        for i, reading in enumerate(volume_spike(values, window)):
            if i < window:
                assert reading.value is None
            else:
                mean = sum(values[i - window : i], Decimal(0)) / window
                assert reading.value is not None
                assert abs(reading.value - values[i] / mean) < Decimal("1e-20")
