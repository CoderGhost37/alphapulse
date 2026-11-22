"""Reading Groww's stocks trade export. Every row here is made up."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from trade_workbook import HEADERS, Line, line, workbook

from alphapulse.groww.trade_file import TradeFileError, parse_trade_file
from alphapulse.models.enums import TransactionType

ALPHA = ("INE000A01011", "ALPHA")
BETA = ("INE000B01012", "BETA")


def test_an_executed_row_is_a_trade_with_exact_figures_and_a_utc_time() -> None:
    parsed = parse_trade_file(
        workbook([line(ALPHA, "BUY", "5.0", "1234.35", "06-04-2026 10:15 AM", "880000000000001")])
    )

    (trade,) = parsed.trades
    assert (parsed.period_start, parsed.period_end) == (date(2026, 4, 1), date(2026, 11, 22))
    assert (trade.isin, trade.symbol, trade.side) == (*ALPHA, TransactionType.BUY)
    assert (trade.quantity, trade.value) == (Decimal(5), Decimal("1234.35"))
    assert trade.executed_at == datetime(2026, 4, 6, 4, 45, tzinfo=UTC)
    assert trade.trade_date == date(2026, 4, 6)
    assert (parsed.rows, parsed.problems, parsed.not_executed) == (1, (), {})


def test_an_afternoon_time_and_the_noon_hour_read_as_ist() -> None:
    parsed = parse_trade_file(
        workbook(
            [
                line(ALPHA, "SELL", "1.0", "10.0", "06-04-2026 03:29 PM", "1"),
                line(ALPHA, "BUY", "1.0", "10.0", "08-04-2026 12:05 PM", "2"),
            ]
        )
    )

    assert [trade.executed_at for trade in parsed.trades] == [
        datetime(2026, 4, 6, 9, 59, tzinfo=UTC),
        datetime(2026, 4, 8, 6, 35, tzinfo=UTC),
    ]


def test_the_key_tells_one_exchange_id_on_two_days_or_two_exchanges_apart() -> None:
    parsed = parse_trade_file(
        workbook(
            [
                line(ALPHA, "BUY", "1.0", "10.0", "06-04-2026 10:00 AM", "77"),
                line(ALPHA, "BUY", "1.0", "10.0", "08-04-2026 10:00 AM", "77"),
                line(ALPHA, "BUY", "1.0", "10.0", "08-04-2026 10:00 AM", "77", exchange="BSE"),
            ]
        )
    )

    assert [trade.key for trade in parsed.trades] == [
        "NSE:77:2026-04-06",
        "NSE:77:2026-04-08",
        "BSE:77:2026-04-08",
    ]


def test_a_row_that_did_not_execute_is_counted_and_is_no_trade() -> None:
    parsed = parse_trade_file(
        workbook(
            [
                line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1"),
                line(ALPHA, "BUY", "0.0", "0.0", "06-04-2026 11:40 AM", "2", status="Cancelled"),
                line(BETA, "SELL", "3.0", "90.0", "08-04-2026 11:40 AM", "3", status="Rejected"),
                line(BETA, "SELL", "3.0", "90.0", "08-04-2026 11:41 AM", "4", status="Rejected"),
            ]
        )
    )

    assert [trade.exchange_ref for trade in parsed.trades] == ["1"]
    assert parsed.not_executed == {"Cancelled": 1, "Rejected": 2}
    assert (parsed.rows, parsed.problems) == (4, ())


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"side": "HOLD"}, "its type is the text 'HOLD', not BUY or SELL"),
        ({"quantity": "2.5"}, "its quantity 2.5 is not a whole number of shares"),
        ({"quantity": "0.0"}, "its quantity is the number 0.0, not a number above 0"),
        ({"quantity": None}, "its quantity is nothing, not a number above 0"),
        ({"value": "-4.0"}, "its value is the number -4.0, not rupees above 0"),
        ({"value": "10.00001"}, "its value 10.00001 has more than 4 decimal places"),
        ({"exchange": "MCX"}, "its exchange is the text 'MCX', not NSE or BSE"),
        ({"ref": "12/34"}, "its exchange id is the text '12/34', not letters and digits"),
        (
            {"at": "2026-04-06 10:15"},
            "its execution time is the text '2026-04-06 10:15', not like 06-04-2026 10:15 AM",
        ),
        ({"status": None}, "its status is nothing"),
    ],
)
def test_an_executed_row_that_cannot_be_read_is_kept_with_its_reason(
    changed: dict[str, str | None], reason: str
) -> None:
    fields: dict[str, str | None] = {
        "side": "BUY",
        "quantity": "5.0",
        "value": "500.0",
        "at": "06-04-2026 10:15 AM",
        "ref": "1",
    }
    row = Line(isin=ALPHA[0], symbol=ALPHA[1], **{**fields, **changed})  # type: ignore[arg-type]
    good = line(BETA, "BUY", "1.0", "10.0", "06-04-2026 10:15 AM", "2")

    parsed = parse_trade_file(workbook([row, good]))

    (problem,) = parsed.problems
    assert (problem.row, problem.isin, problem.symbol, problem.reason) == (7, *ALPHA, reason)
    assert [trade.isin for trade in parsed.trades] == [BETA[0]]


def test_a_row_without_an_isin_refuses_the_file() -> None:
    rows = [
        line(ALPHA, "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "1"),
        Line(None, "GHOST", "BUY", "5.0", "500.0", "06-04-2026 10:15 AM", "2"),
    ]

    with pytest.raises(TradeFileError, match="row 8 has nothing for its ISIN"):
        parse_trade_file(workbook(rows))


def test_a_workbook_with_other_columns_is_not_the_export() -> None:
    headers = [*HEADERS[:5], "Price", *HEADERS[6:]]

    with pytest.raises(TradeFileError, match="not Groww's stocks trade export"):
        parse_trade_file(workbook([], headers=headers))


def test_a_file_that_states_no_period_is_refused() -> None:
    with pytest.raises(TradeFileError, match="states the period"):
        parse_trade_file(workbook([], period="Trades"))


def test_a_file_that_is_not_a_workbook_or_has_two_sheets_is_refused() -> None:
    with pytest.raises(TradeFileError, match="not a ZIP file"):
        parse_trade_file(b"Stock name,Symbol\n")
    with pytest.raises(TradeFileError, match="has 2 sheets"):
        parse_trade_file(workbook([], sheets=("Sheet1", "Sheet2")))


def test_an_export_with_no_trades_in_its_period_reads_as_empty() -> None:
    parsed = parse_trade_file(workbook([]))

    assert (parsed.rows, parsed.trades) == (0, ())
