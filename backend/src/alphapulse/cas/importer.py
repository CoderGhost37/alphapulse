"""Import a CAMS and KFintech Detailed CAS into the ledger, a scheme at a time and only when its
rows account for the whole holding the statement shows.

A folio is `account(kind=folio)`, with the AMC as its institution and the folio number,
spaces removed, as its number. A scheme is the stored AMFI scheme its ISIN names, or its AMFI
code when the stored scheme has no ISIN, and its plan, option and AMC must agree with the
statement's. Each unit row becomes a transaction with `source = cas`, and the holding's lots
are rebuilt through the FIFO engine as any ledger change rebuilds them.

A row has no id, so its `source_ref` is a hash of the folio, the scheme's AMFI code, the date,
casparser's kind, the units, the amount and how many identical rows came before it in the
statement. So a later statement that overlaps an earlier one adds only the rows the earlier one
did not hold, and two identical purchases on one day are still two.

Mapping. A purchase or SIP instalment is a buy, a redemption a sell, a switch or STP leg a
switch in or out, and a reinvested IDCW a dividend reinvestment. The amount is the statement's
amount, which CAMS prints after stamp duty; the stamp duty row on the same day is the buy's
fees, so the lot costs what was paid. An STT row marks the same day's redemption as STT paid
and adds nothing to it, since the Act allows no deduction for STT. A rejected purchase and the
reversal that cancels it, same units and amount, are both left out. A cash IDCW moves no units
and is noted, not stored, with any TDS on it.

Blocked. A scheme is left untouched, with nothing of it written, and listed with every reason
when any of these hold: a row the ledger cannot treat safely (a segregated portfolio, a gift,
a merger, units that arrive with no cost such as a transfer, a reversal with no purchase to
cancel, a row casparser could not classify); casparser's own check that the rows add up to the
printed running balance failed; the statement opens with units and the ledger holds no history
that ends at that balance; the ISIN or code names no stored scheme, more than one, or one whose
plan, option or AMC differs; the holding has transactions entered by hand; a row an earlier
import stored now reads differently; or, after the rows are added, the lots oversell or do not
hold exactly the statement's closing units on its last day.

The whole import runs in one savepoint and each scheme in one inside it, so a failure leaves
the earlier book as it was, and a check rolls everything back.
"""

import hashlib
import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from alphapulse.cas.statement import CasFolio, CasRow, CasScheme, CasStatement
from alphapulse.clock import IST
from alphapulse.ledger.accounts import create_account
from alphapulse.ledger.audit import audit
from alphapulse.ledger.rebuild import day_text, describe, rebuild_with_dependents
from alphapulse.ledger.transactions import (
    MONEY_LIMIT,
    MONEY_PLACES,
    PRICE_LIMIT,
    PRICE_PLACES,
    QUANTITY_LIMIT,
    QUANTITY_PLACES,
    state_of,
)
from alphapulse.lots.engine import NOT_BLOCKING
from alphapulse.lots.store import SchemeHolding
from alphapulse.models import Account, CasImport, Scheme, Transaction
from alphapulse.models.enums import AccountKind, SchemePlan, Source, TransactionType

log = logging.getLogger(__name__)

KEY_POLICY = "cas-row/1"
_LOCK_KEY = 0x0CA5_1A70
_ACQUIRE = {
    "PURCHASE": TransactionType.BUY,
    "PURCHASE_SIP": TransactionType.BUY,
    "SWITCH_IN": TransactionType.SWITCH_IN,
    "DIVIDEND_REINVEST": TransactionType.DIVIDEND_REINVESTMENT,
}
_DISPOSE = {"REDEMPTION": TransactionType.SELL, "SWITCH_OUT": TransactionType.SWITCH_OUT}
_UNSAFE = {
    "SEGREGATION": "a segregated portfolio, whose units and cost the ledger cannot split",
    "GIFT_IN": "units gifted in, which arrive with no cost of their own",
    "GIFT_OUT": "units gifted out, which are not a sale",
    "SWITCH_IN_MERGER": "units from a scheme merger, which keep the old units' cost and dates",
    "SWITCH_OUT_MERGER": "units leaving in a scheme merger, which is not a sale",
    "UNKNOWN": "a row with no units that casparser could not classify",
}


class CasImportRefusedError(ValueError):
    """Nothing in the statement can be imported, whatever its rows hold."""


class Verdict(StrEnum):
    IMPORTED = "imported"
    ALREADY_IMPORTED = "already_imported"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class Outcome:
    amc: str
    folio: str
    name: str
    isin: str | None
    amfi_code: int | None
    verdict: Verdict
    # Rows that move units, after fees and reversals are folded in.
    rows: int
    added: int
    on_file: int
    # The statement's closing units and what the lots hold on its last day.
    closing: Decimal
    held: Decimal | None
    reasons: tuple[str, ...]
    # What the ledger leaves out without harm, such as a cash IDCW.
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CasImportResult:
    checked_only: bool
    import_id: int | None
    parser: str
    file_type: str
    period_from: date | None
    period_to: date
    digest: str
    folios: int
    outcomes: tuple[Outcome, ...]
    warnings: tuple[str, ...]

    def count(self, verdict: Verdict) -> int:
        return sum(1 for outcome in self.outcomes if outcome.verdict is verdict)

    @property
    def added(self) -> int:
        return sum(outcome.added for outcome in self.outcomes)

    @property
    def on_file(self) -> int:
        return sum(outcome.on_file for outcome in self.outcomes)


@dataclass
class Planned:
    """A transaction to write, from one unit row and the fee rows folded into it."""

    index: int
    on: date
    kind: str
    type: TransactionType
    quantity: Decimal
    price: Decimal
    amount: Decimal
    fees: Decimal = Decimal(0)
    stt_paid: bool = False
    cancelled: bool = False
    key: str = ""


@dataclass
class Plan:
    rows: list[Planned] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def live(self) -> list[Planned]:
        return [row for row in self.rows if not row.cancelled]


def _plain(value: Decimal) -> str:
    return f"{value.normalize():f}"


def _rupees(value: Decimal) -> str:
    return f"₹{_plain(abs(value))}"


def _places(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def _fits(value: Decimal, places: int, limit: Decimal) -> bool:
    return _places(value) <= places and abs(value) < limit


def unit_price(amount: Decimal, quantity: Decimal) -> Decimal:
    with localcontext() as context:
        context.prec = 60
        return (amount / quantity).quantize(Decimal(1).scaleb(-PRICE_PLACES), ROUND_HALF_EVEN)


def _unit_row(index: int, row: CasRow, plan: Plan) -> Planned | None:
    on = day_text(row.on)
    if row.kind in _ACQUIRE:
        type_, wanted = _ACQUIRE[row.kind], 1
    else:
        type_, wanted = _DISPOSE[row.kind], -1
    if row.units is None or row.units * wanted <= 0:
        plan.reasons.append(f"The {row.kind.lower()} on {on} has no units in the right direction.")
        return None
    if row.reversal_words:
        plan.reasons.append(
            f"The row on {on} reads as a reversal or rejection but adds or removes units as a "
            f"{row.kind.lower()}, so it cannot be told apart from a real one."
        )
        return None
    if row.amount is None or row.amount == 0:
        plan.reasons.append(
            f"The {_plain(abs(row.units))} units on {on} carry no amount, as a transfer or "
            "transmission does, so their cost is unknown."
        )
        return None
    quantity, amount = abs(row.units), abs(row.amount)
    price = row.nav if row.nav is not None and row.nav > 0 else unit_price(amount, quantity)
    if not (
        _fits(quantity, QUANTITY_PLACES, QUANTITY_LIMIT)
        and _fits(price, PRICE_PLACES, PRICE_LIMIT)
        and _fits(amount, MONEY_PLACES, MONEY_LIMIT)
    ):
        plan.reasons.append(f"The row on {on} has more decimal places than the ledger keeps.")
        return None
    return Planned(index, row.on, row.kind, type_, quantity, price, amount)


def _nearest(rows: list[Planned], index: int, on: date, acquiring: bool) -> Planned | None:
    """The unit row a fee row belongs to: the closest one before it on the same day, else the
    closest one after it. A purchase a reversal cancelled still owns its fees, which go with it.
    """
    same = [row for row in rows if row.on == on and (row.type in _ACQUIRE.values()) == acquiring]
    before = [row for row in same if row.index < index]
    after = [row for row in same if row.index > index]
    if before:
        return before[-1]
    return after[0] if after else None


def plan_rows(scheme: CasScheme) -> Plan:
    """The transactions the scheme's rows make, and why any row cannot be treated safely. Pure:
    it reads only the statement.
    """
    plan = Plan()
    fees: list[tuple[int, CasRow]] = []
    payouts: set[date] = set()
    reversals: set[date] = set()
    for index, row in enumerate(scheme.rows):
        on = day_text(row.on)
        if row.kind in _UNSAFE:
            plan.reasons.append(f"The row on {on} is {_UNSAFE[row.kind]}.")
        elif row.kind in _ACQUIRE or row.kind in _DISPOSE:
            planned = _unit_row(index, row, plan)
            if planned is not None:
                plan.rows.append(planned)
        elif row.kind == "REVERSAL":
            target = next(
                (
                    each
                    for each in reversed(plan.rows)
                    if not each.cancelled
                    and each.type in _ACQUIRE.values()
                    and each.on <= row.on
                    and row.units is not None
                    and each.quantity == -row.units
                    and row.amount is not None
                    and each.amount == abs(row.amount)
                ),
                None,
            )
            if target is None:
                plan.reasons.append(
                    f"The reversal on {on} matches no earlier purchase in this statement of the "
                    "same units and amount."
                )
            else:
                target.cancelled = True
                reversals.add(row.on)
        elif row.kind == "DIVIDEND_PAYOUT":
            if row.units:
                plan.reasons.append(
                    f"The IDCW payout on {on} moves units, which a payout never does."
                )
            else:
                payouts.add(row.on)
                amount = f" of {_rupees(row.amount)}" if row.amount is not None else ""
                plan.notes.append(
                    f"A cash IDCW{amount} on {on} is not recorded; units are unaffected."
                )
        elif row.kind in ("STAMP_DUTY_TAX", "STT_TAX", "TDS_TAX"):
            fees.append((index, row))
        elif row.kind == "MISC":
            if row.amount is not None and row.amount != 0:
                plan.reasons.append(
                    f"The row on {on} has an amount of {_rupees(row.amount)} but no units, and "
                    "casparser could not classify it."
                )
        else:
            plan.reasons.append(f"The row on {on} is of a kind the import does not know.")
    for index, row in fees:
        on = day_text(row.on)
        if row.kind == "TDS_TAX":
            if row.on not in payouts:
                plan.reasons.append(f"The TDS on {on} goes with no IDCW payout on that day.")
            continue
        if row.amount is None:
            plan.reasons.append(f"The {_fee_name(row)} row on {on} has no amount.")
            continue
        if row.amount < 0:
            # A refunded fee goes with the purchase a reversal on the same day cancelled.
            if row.on not in reversals:
                plan.reasons.append(
                    f"The {_fee_name(row)} on {on} is a refund of {_rupees(row.amount)} with no "
                    "reversal on that day."
                )
            continue
        acquiring = row.kind == "STAMP_DUTY_TAX"
        owner = _nearest(plan.rows, index, row.on, acquiring)
        if owner is None:
            what = "purchase" if acquiring else "redemption or switch out"
            plan.reasons.append(f"The {_fee_name(row)} on {on} goes with no {what} on that day.")
        elif owner.cancelled:
            # The fee went with a purchase a reversal cancelled, so it goes with it.
            continue
        elif acquiring:
            owner.fees += row.amount
            if not _fits(owner.fees, MONEY_PLACES, MONEY_LIMIT):
                plan.reasons.append(
                    f"The stamp duty on {on} has more places than the ledger keeps."
                )
        else:
            owner.stt_paid = True
    return plan


def _fee_name(row: CasRow) -> str:
    return {"STAMP_DUTY_TAX": "stamp duty", "STT_TAX": "STT"}.get(row.kind, row.kind)


def keyed(plan: Plan, folio: str, amfi_code: int) -> list[Planned]:
    """The plan's live rows, each with its dedupe key."""
    seen: Counter[tuple[str, ...]] = Counter()
    rows = []
    for row in plan.live:
        fields = (
            KEY_POLICY,
            folio,
            str(amfi_code),
            row.on.isoformat(),
            row.kind,
            _plain(row.quantity),
            _plain(row.amount),
        )
        seen[fields] += 1
        text = "|".join((*fields, str(seen[fields])))
        rows.append(replace(row, key="cas:" + hashlib.sha256(text.encode()).hexdigest()))
    return rows


# Scheme matching


def _words(text: str | None) -> str:
    return " ".join((text or "").lower().replace("-", " ").split())


def _plan_of(text: str) -> SchemePlan | None:
    words = _words(text)
    if "direct" in words:
        return SchemePlan.DIRECT
    if "regular" in words:
        return SchemePlan.REGULAR
    return None


def _option_of(text: str) -> str | None:
    words = _words(text)
    if "growth" in words:
        return "growth"
    if "idcw" in words or "dividend" in words or "income distribution" in words:
        return "idcw"
    return None


def _amc_word(text: str) -> str:
    words = _words(text).split()
    return words[0] if words else ""


def resolve(session: Session, cas: CasScheme, amc: str) -> Scheme | str:
    """The stored scheme the statement's scheme is, or why it cannot be named safely."""
    by_isin: list[Scheme] = []
    if cas.isin:
        by_isin = list(
            session.scalars(
                select(Scheme)
                .where(
                    or_(
                        Scheme.isin_payout_or_growth == cas.isin,
                        Scheme.isin_reinvestment == cas.isin,
                    )
                )
                .order_by(Scheme.amfi_code)
            )
        )
    by_code = None
    if cas.amfi_code is not None:
        by_code = session.scalars(
            select(Scheme).where(Scheme.amfi_code == cas.amfi_code)
        ).one_or_none()
    codes = f"ISIN {cas.isin or 'none'}, AMFI code {cas.amfi_code or 'none'}"
    if len(by_isin) == 1:
        found = by_isin[0]
        if by_code is not None and by_code.id != found.id:
            return (
                f"Its ISIN {cas.isin} is AMFI scheme {found.amfi_code} but its AMFI code is "
                f"{cas.amfi_code}, so which scheme it is cannot be told."
            )
    elif by_isin:
        picked = [row for row in by_isin if by_code is not None and row.id == by_code.id]
        if len(picked) != 1:
            numbers = ", ".join(str(row.amfi_code) for row in by_isin)
            return (
                f"Its ISIN {cas.isin} belongs to AMFI schemes {numbers}, so which it is cannot "
                "be told."
            )
        found = picked[0]
    elif by_code is not None:
        stored = {by_code.isin_payout_or_growth, by_code.isin_reinvestment} - {None}
        if cas.isin and stored:
            return (
                f"Its AMFI code {cas.amfi_code} is stored with the ISIN "
                f"{', '.join(sorted(s for s in stored if s))}, not {cas.isin}."
            )
        found = by_code
    else:
        return (
            f"No stored AMFI scheme has its {codes}. The daily AMFI NAV job stores every open "
            "scheme; a closed or merged one is not in AMFI's file."
        )
    plan_said, plan_stored = _plan_of(cas.name), found.plan
    if plan_said is not None and plan_stored is not None and plan_said is not plan_stored:
        return (
            f"The statement calls it a {plan_said.value} plan but AMFI scheme {found.amfi_code} "
            f"is the {plan_stored.value} plan."
        )
    option_said = _option_of(cas.name)
    option_stored = (
        "idcw"
        if cas.isin is not None and cas.isin == found.isin_reinvestment
        else _option_of(found.option or "") or _option_of(found.name)
    )
    if option_said is not None and option_stored is not None and option_said != option_stored:
        return (
            f"The statement calls it a {option_said} option but AMFI scheme {found.amfi_code} "
            f"is the {option_stored} option."
        )
    if _amc_word(amc) != _amc_word(found.amc):
        return f"The statement's AMC is {amc} but AMFI scheme {found.amfi_code} is {found.amc}'s."
    return found


# Writing


def _folio_account(session: Session, folio: CasFolio, now: datetime) -> Account:
    found = session.scalars(
        select(Account).where(
            Account.kind == AccountKind.FOLIO,
            Account.institution == folio.amc,
            Account.number == folio.number,
        )
    ).one_or_none()
    if found is not None:
        return found
    return create_account(session, AccountKind.FOLIO, folio.amc, folio.number, now=now)


def _signed(row: Transaction) -> Decimal:
    if row.type in (TransactionType.SELL, TransactionType.SWITCH_OUT):
        return -row.quantity
    return row.quantity


def _units_on(rows: list[Transaction], day: date, *, before: bool = False) -> Decimal:
    return sum(
        (
            _signed(row)
            for row in rows
            if (row.trade_date < day if before else row.trade_date <= day)
        ),
        Decimal(0),
    )


def _holding_rows(session: Session, holding: SchemeHolding) -> list[Transaction]:
    return list(
        session.scalars(
            select(Transaction).where(
                Transaction.account_id == holding.account_id,
                Transaction.scheme_id == holding.scheme_id,
            )
        )
    )


def _clash(
    stored: dict[str, Transaction], rows: list[Planned], holding: SchemeHolding
) -> str | None:
    for row in rows:
        found = stored.get(row.key)
        if found is None:
            continue
        if (found.account_id, found.scheme_id) != (holding.account_id, holding.scheme_id):
            return (
                f"The {row.kind.lower()} on {day_text(row.on)} is already imported for another "
                "holding."
            )
        if (
            found.type,
            found.trade_date,
            found.quantity,
            found.amount,
            found.fees,
            found.stt_paid,
        ) != (
            row.type,
            row.on,
            row.quantity,
            row.amount,
            row.fees,
            row.stt_paid,
        ):
            return (
                f"The {row.kind.lower()} on {day_text(row.on)} differs from the row an earlier "
                "statement stored."
            )
    return None


def _settle(
    session: Session,
    statement: CasStatement,
    folio: CasFolio,
    cas: CasScheme,
    period_to: date,
    now: datetime,
) -> Outcome:
    """Import the scheme's rows or leave it untouched, in one savepoint."""
    plan = plan_rows(cas)

    def outcome(
        verdict: Verdict,
        *,
        reasons: list[str] | tuple[str, ...] = (),
        added: int = 0,
        on_file: int = 0,
        held: Decimal | None = None,
        amfi_code: int | None = cas.amfi_code,
    ) -> Outcome:
        return Outcome(
            amc=folio.amc,
            folio=folio.number,
            name=cas.name,
            isin=cas.isin,
            amfi_code=amfi_code,
            verdict=verdict,
            rows=len(plan.live),
            added=added,
            on_file=on_file,
            closing=cas.closing,
            held=held,
            reasons=tuple(reasons),
            notes=tuple(plan.notes),
        )

    reasons = list(plan.reasons)
    reasons += [f"casparser: {warning}" for warning in cas.warnings]
    if cas.closing_calculated != cas.closing:
        reasons.append(
            f"Its rows add up to {_plain(cas.closing_calculated)} units but the statement closes "
            f"at {_plain(cas.closing)}, so a row is missing or misread."
        )

    savepoint = session.begin_nested()
    found = resolve(session, cas, folio.amc)
    if isinstance(found, str):
        savepoint.rollback()
        return outcome(Verdict.BLOCKED, reasons=[found, *reasons])
    if reasons:
        savepoint.rollback()
        return outcome(Verdict.BLOCKED, reasons=reasons, amfi_code=found.amfi_code)

    account = _folio_account(session, folio, now)
    holding = SchemeHolding(account.id, found.id)
    rows = keyed(plan, folio.number, found.amfi_code)
    existing = _holding_rows(session, holding)

    def blocked(*why: str) -> Outcome:
        savepoint.rollback()
        return outcome(Verdict.BLOCKED, reasons=why, amfi_code=found.amfi_code)

    by_hand = [row for row in existing if row.source is not Source.CAS]
    if by_hand:
        return blocked(
            f"The folio holds {len(by_hand)} transaction(s) of this scheme entered by hand. "
            "Delete them on Portfolio to import the statement, or keep entering this scheme by "
            "hand."
        )
    stored = (
        {
            row.source_ref: row
            for row in session.scalars(
                select(Transaction).where(
                    Transaction.source == Source.CAS,
                    Transaction.source_ref.in_([row.key for row in rows]),
                )
            )
        }
        if rows
        else {}
    )
    clash = _clash(stored, rows, holding)
    if clash is not None:
        return blocked(clash)
    if cas.opening != 0:
        if statement.period_from is None:
            return blocked(
                f"It opens with {_plain(cas.opening)} units and the statement's start date "
                "cannot be read."
            )
        before = _units_on(existing, statement.period_from, before=True)
        if before != cas.opening:
            return blocked(
                f"It opens with {_plain(cas.opening)} units on {day_text(statement.period_from)}, "
                f"and the ledger holds {_plain(before)} before then, so earlier rows are missing: "
                "request the statement since inception."
            )

    new = [row for row in rows if row.key not in stored]
    if not new:
        held = _units_on(existing, period_to)
        if held != cas.closing:
            return blocked(
                f"Its lots hold {_plain(held)} units on {day_text(period_to)} but the statement "
                f"closes at {_plain(cas.closing)}."
            )
        # Nothing to write, and a folio account made only for this scheme is not kept.
        savepoint.rollback()
        return outcome(
            Verdict.ALREADY_IMPORTED, on_file=len(rows), held=held, amfi_code=found.amfi_code
        )
    written = [
        Transaction(
            account_id=account.id,
            scheme_id=found.id,
            type=row.type,
            trade_date=row.on,
            executed_at=None,
            quantity=row.quantity,
            price=row.price,
            amount=row.amount,
            fees=row.fees,
            source=Source.CAS,
            source_ref=row.key,
            raw_artifact_id=None,
            stt_paid=row.stt_paid,
        )
        for row in new
    ]
    session.add_all(written)
    session.flush()
    book = rebuild_with_dependents(session, holding)
    issues = [issue for issue in book.issues if issue.kind not in NOT_BLOCKING]
    if issues:
        return blocked(*(describe(issue, book) for issue in issues))
    held = _units_on(_holding_rows(session, holding), period_to)
    if held != cas.closing:
        return blocked(
            f"Its lots hold {_plain(held)} units on {day_text(period_to)} but the statement closes "
            f"at {_plain(cas.closing)}."
        )
    for row in written:
        audit(
            session,
            action="transaction_import",
            entity_type="transaction",
            entity_id=row.id,
            before=None,
            after=state_of(session, row) | {"source": row.source.value},
            now=now,
        )
    savepoint.commit()
    return outcome(
        Verdict.IMPORTED,
        added=len(written),
        on_file=len(rows) - len(written),
        held=held,
        amfi_code=found.amfi_code,
    )


def _details(result_outcomes: tuple[Outcome, ...], warnings: tuple[str, ...]) -> dict[str, Any]:
    return {
        "blocked": [
            {"amc": o.amc, "name": o.name, "reasons": list(o.reasons)}
            for o in result_outcomes
            if o.verdict is Verdict.BLOCKED
        ],
        "notes": [note for o in result_outcomes for note in o.notes],
        "warnings": list(warnings),
    }


def import_statement(
    session: Session,
    statement: CasStatement,
    *,
    now: datetime,
    check_only: bool = False,
) -> CasImportResult:
    """Import the statement in the caller's transaction, or with `check_only` say what an import
    would do and write nothing. Raises `CasImportRefusedError` before anything is written when
    the statement as a whole cannot be used.
    """
    period_to = statement.period_to
    if period_to is None:
        raise CasImportRefusedError(
            "The statement's period cannot be read, so no row can be dated."
        )
    today = now.astimezone(IST).date()
    if period_to > today:
        raise CasImportRefusedError(
            f"The statement runs to {day_text(period_to)}, after today, {day_text(today)}."
        )
    if not any(folio.schemes for folio in statement.folios):
        raise CasImportRefusedError("The statement lists no scheme.")
    # One import at a time, so a second one waits and then finds the first one's rows stored.
    session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))
    whole = session.begin_nested()
    try:
        settled = [
            _settle(session, statement, folio, scheme, period_to, now)
            for folio in statement.folios
            for scheme in folio.schemes
        ]
    except BaseException:
        whole.rollback()
        raise
    outcomes = tuple(sorted(settled, key=lambda o: (o.amc, o.name, o.folio)))
    import_id = None
    if check_only:
        whole.rollback()
    else:
        row = CasImport(
            imported_at=now,
            file_type=statement.file_type,
            period_from=statement.period_from,
            period_to=period_to,
            parser=statement.parser,
            digest=statement.digest,
            folios=len(statement.folios),
            schemes=len(outcomes),
            imported=sum(1 for o in outcomes if o.verdict is Verdict.IMPORTED),
            already_imported=sum(1 for o in outcomes if o.verdict is Verdict.ALREADY_IMPORTED),
            blocked=sum(1 for o in outcomes if o.verdict is Verdict.BLOCKED),
            transactions_added=sum(o.added for o in outcomes),
            transactions_on_file=sum(o.on_file for o in outcomes),
            details=_details(outcomes, statement.warnings),
        )
        session.add(row)
        session.flush()
        import_id = row.id
        whole.commit()
    result = CasImportResult(
        checked_only=check_only,
        import_id=import_id,
        parser=statement.parser,
        file_type=statement.file_type,
        period_from=statement.period_from,
        period_to=period_to,
        digest=statement.digest,
        folios=len(statement.folios),
        outcomes=outcomes,
        warnings=statement.warnings,
    )
    log.info(
        "CAS read",
        extra={
            "checked_only": check_only,
            "schemes": len(outcomes),
            "imported": result.count(Verdict.IMPORTED),
            "already_imported": result.count(Verdict.ALREADY_IMPORTED),
            "blocked": result.count(Verdict.BLOCKED),
            "transactions_added": result.added,
        },
    )
    return result
