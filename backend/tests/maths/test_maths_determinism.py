import decimal
import hashlib

from maths_fixtures import bars, closes, highs, volumes

from alphapulse.maths import (
    atr,
    drawdown,
    ema,
    macd,
    rolling_high,
    rsi,
    sma,
    volume_spike,
)


def everything() -> str:
    """Every indicator over the fixture, as one string of exact decimal digits."""
    lines: list[str] = []
    for readings in (
        sma(closes(), 20),
        ema(closes(), 21),
        rsi(closes(), 14),
        atr(bars(), 14),
        rolling_high(highs(), 252),
        drawdown(closes()),
        volume_spike(volumes(), 20),
    ):
        lines += [str(r.value) for r in readings]
    for m in macd(closes()):
        lines += [str(m.line.value), str(m.signal.value), str(m.histogram.value)]
    return "\n".join(lines)


def test_the_same_input_gives_the_same_output_bit_for_bit() -> None:
    assert everything() == everything()


def test_a_callers_decimal_context_cannot_change_a_result() -> None:
    expected = everything()
    with decimal.localcontext() as ctx:
        ctx.prec = 6
        ctx.rounding = decimal.ROUND_DOWN
        assert everything() == expected


def test_results_match_a_pinned_digest_so_a_platform_or_python_change_is_noticed() -> None:
    digest = hashlib.sha256(everything().encode()).hexdigest()
    assert digest == PINNED_DIGEST


PINNED_DIGEST = "36abfa537ac12f7cef3bd61509af35352b0b38373d586cf938eb815cc29e63bd"
