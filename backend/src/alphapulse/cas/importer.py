"""Import a CAMS and KFintech Detailed CAS into the ledger, a scheme at a time and only when its
rows account for the whole holding the statement shows.

A folio is `account(kind=folio)`, with the AMC as its institution and the folio number,
spaces removed, as its number. An existing folio account of that number is reused when its AMC
names the same fund house (`amcs.same`, so "HDFC" is "HDFC Mutual Fund"). A scheme is the
stored AMFI scheme the ISIN printed in its heading names, or the AMFI code casparser's table
gives that ISIN when the stored scheme has no ISIN, and its plan, option and AMC must agree
with the statement's. casparser's guess from the name when no ISIN is printed is never used.
Each unit row becomes a transaction with `source = cas`, and the holding's lots are rebuilt
through the FIFO engine as any ledger change rebuilds them.

A row has no id, so its `source_ref` is a hash of the folio, the scheme's AMFI code, the date,
the direction of its units, the ledger type, the units, the amount and how many identical rows
came before it in the statement. casparser's own kind is left out, since it comes from the
description, which CAMS and KFintech word differently. So a later statement that overlaps an
earlier one adds only the rows the earlier one did not hold, and two identical purchases on
one day are still two. A row stored from an earlier statement inside the new one's period
must be in it again, or the scheme is blocked: the new statement corrects or reverses it.

Mapping. A purchase or SIP instalment is a buy, a redemption a sell, a switch or STP leg a
switch in or out, and a reinvested IDCW a dividend reinvestment. The amount is the statement's
amount, which CAMS prints after stamp duty; the stamp duty row on the same day is the buy's
fees, so the lot costs what was paid. An STT row marks the same day's redemption as STT paid
and adds nothing to it, since the Act allows no deduction for STT. A rejected purchase and the
reversal that cancels it, same units and amount, are both left out. A cash IDCW moves no units
and is noted, not stored, with any TDS on it. TDS on a reinvested IDCW is noted too: the
reinvested amount is already net of it, so the new units cost what was reinvested.

Blocked. A scheme is left untouched, with nothing of it written, and listed with every reason
when any of these hold: a row the ledger cannot treat safely (a segregated portfolio, a gift, a
merger, a transmission, a transfer, a bonus, a consolidation, units that arrive with no cost,
an amount whose sign disagrees with its units, a reversal that matches no purchase or SIP
instalment or more than one, a row casparser could not classify); a reversal whose purchase may
be one an earlier statement stored before this one starts; units bought on one day, at
different costs per unit, listed in another order than the ledger would hold them; a row dated
outside the statement's period; casparser's own check that the rows add up to the printed
running balance failed; the statement opens with units and the CAS rows stored before its start
do not end at exactly that balance; no ISIN was printed, or it names no stored scheme, more
than one, or one whose plan, option or AMC differs; other sections of the statement identify
the same holding and do not all name one stored scheme and read the same (sections of one folio
are one holding when they name one stored scheme; when they share a printed ISIN or one prints
an ISIN of the scheme the other names, under AMCs not told apart, and under an AMC that may or
may not be the same only when each printing heading may be just one fund house listing that
ISIN; or, under one AMC, when they share an AMFI code, or a registrar's code unless both print
different ISINs; directly or through another section; every such section is blocked, whatever
their order); an existing folio of that number is under an AMC name that may or may not be the
same fund house; the holding has transactions entered by hand; a row an earlier import stored
now reads differently or is missing from the statement; or, after the rows are added, the lots
oversell or do not hold exactly the statement's closing units on its last day.

The whole import runs in one savepoint and each scheme in one inside it, so a failure leaves
the earlier book as it was, and a check rolls everything back.
"""

import hashlib
import json
import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import StrEnum
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from alphapulse.cas import amcs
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

KEY_POLICY = "cas-row/2"
_LOCK_KEY = 0x0CA5_1A70
_ACQUIRE = {
    "PURCHASE": TransactionType.BUY,
    "PURCHASE_SIP": TransactionType.BUY,
    "SWITCH_IN": TransactionType.SWITCH_IN,
    "DIVIDEND_REINVEST": TransactionType.DIVIDEND_REINVESTMENT,
}
_DISPOSE = {"REDEMPTION": TransactionType.SELL, "SWITCH_OUT": TransactionType.SWITCH_OUT}
# Only money paid in can bounce, so a reversal can cancel a purchase or SIP instalment and never
# a switch in or a reinvested IDCW.
_REVERSIBLE = TransactionType.BUY
_UNSAFE = {
    "SEGREGATION": "a segregated portfolio, whose units and cost the ledger cannot split",
    "GIFT_IN": "units gifted in, which arrive with no cost of their own",
    "GIFT_OUT": "units gifted out, which are not a sale",
    "SWITCH_IN_MERGER": "units from a scheme merger, which keep the old units' cost and dates",
    "SWITCH_OUT_MERGER": "units leaving in a scheme merger, which is not a sale",
    "UNKNOWN": "a row with no units that casparser could not classify",
}
# What a row's description names, when casparser took it for a purchase or a redemption.
_EVENTS = {
    "transmission": "a transmission, whose units keep the earlier holder's cost and dates",
    "transfer": "a transfer of units, which is not a purchase or a sale",
    "merger": "part of a scheme merger, which keeps the old units' cost and dates",
    "consolidation": "a consolidation of folios or units, which is not a purchase or a sale",
    "bonus": "bonus units, which arrive with no cost of their own",
    "segregation": "a segregated portfolio, whose units and cost the ledger cannot split",
    "gift": "a gift of units, which is not a purchase or a sale",
    "demat": "a move of units to or from a demat account, which is not a purchase or a sale",
    "pledge": "a pledge, lien or its invocation, which the ledger cannot follow",
    "split": "a unit split, which changes units without a purchase or a sale",
}


class CasImportRefusedError(ValueError):
    """Nothing in the statement can be imported, whatever its rows hold."""


class CasPlanChangedError(ValueError):
    """What the import would write differs from what the check that preceded it showed."""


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
    # The dedupe keys of the rows it writes, which the plan's digest covers.
    keys: tuple[str, ...] = ()
    # The folio account whose lots end at the statement's closing units, for a kept scheme.
    account_id: int | None = None
    # False when which stored scheme it is could not be told, so `amfi_code` names none.
    named: bool = True


@dataclass(frozen=True)
class CasImportResult:
    checked_only: bool
    import_id: int | None
    parser: str
    file_type: str
    period_from: date | None
    period_to: date
    # The statement's digest, as read.
    digest: str
    # A digest of the statement and of what the import writes and blocks against the book as
    # it is now, so a confirmed import can be held to the check.
    plan_digest: str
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


@dataclass(frozen=True)
class Reversed:
    """A reversal and the purchase in the statement it cancelled."""

    on: date
    quantity: Decimal
    amount: Decimal


@dataclass
class Plan:
    rows: list[Planned] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    reversed: list[Reversed] = field(default_factory=list)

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
    if row.amount * row.units < 0:
        plan.reasons.append(
            f"The {row.kind.lower()} on {on} has an amount whose sign disagrees with its units."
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
        if row.event is not None and (row.units or row.amount):
            plan.reasons.append(f"The row on {on} is {_EVENTS[row.event]}.")
        elif row.kind in _UNSAFE:
            plan.reasons.append(f"The row on {on} is {_UNSAFE[row.kind]}.")
        elif row.kind in _ACQUIRE or row.kind in _DISPOSE:
            planned = _unit_row(index, row, plan)
            if planned is not None:
                plan.rows.append(planned)
        elif row.kind == "REVERSAL":
            if row.units is None or row.amount is None or row.units >= 0 or row.amount > 0:
                plan.reasons.append(
                    f"The reversal on {on} does not take units and an amount out, as reversing "
                    "a purchase does."
                )
                continue
            targets = [
                each
                for each in plan.rows
                if not each.cancelled
                and each.type is _REVERSIBLE
                and each.on <= row.on
                and each.quantity == -row.units
                and each.amount == -row.amount
            ]
            if not targets:
                plan.reasons.append(
                    f"The reversal on {on} matches no earlier purchase in this statement of the "
                    "same units and amount."
                )
            elif len(targets) > 1:
                plan.reasons.append(
                    f"The reversal on {on} matches {len(targets)} earlier purchases of the same "
                    "units and amount, so which one it cancels cannot be told."
                )
            else:
                targets[0].cancelled = True
                reversals.add(row.on)
                plan.reversed.append(Reversed(row.on, targets[0].quantity, targets[0].amount))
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
            if row.units:
                plan.reasons.append(
                    f"The row on {on} moves {_plain(abs(row.units))} units, and casparser could "
                    "not classify it."
                )
            elif row.amount is not None and row.amount != 0:
                plan.reasons.append(
                    f"The row on {on} has an amount of {_rupees(row.amount)} but no units, and "
                    "casparser could not classify it."
                )
        else:
            plan.reasons.append(f"The row on {on} is of a kind the import does not know.")
    reinvested = {row.on for row in plan.live if row.type is TransactionType.DIVIDEND_REINVESTMENT}
    for index, row in fees:
        on = day_text(row.on)
        if row.kind == "TDS_TAX":
            if row.on in reinvested and row.on not in payouts:
                amount = f" of {_rupees(row.amount)}" if row.amount is not None else ""
                plan.notes.append(
                    f"TDS{amount} on the IDCW reinvested on {on} is not recorded; the new units "
                    "cost the amount reinvested."
                )
            elif row.on not in payouts:
                plan.reasons.append(
                    f"The TDS on {on} goes with no IDCW paid out or reinvested on that day."
                )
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
            "out" if row.type in _DISPOSE.values() else "in",
            row.type.value,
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


def resolve(session: Session, cas: CasScheme, amc: str) -> Scheme | str:
    """The stored scheme the statement's scheme is, or why it cannot be named safely."""
    if cas.isin is None:
        return (
            "The statement prints no ISIN for it, so which scheme it is cannot be told; "
            "casparser's guess from its name is not used."
        )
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
        if stored:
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
    # The printed ISIN names the scheme, so only two fund houses told apart block it.
    if amcs.same(amc, found.amc) is False:
        return f"The statement's AMC is {amc} but AMFI scheme {found.amfi_code} is {found.amc}'s."
    return found


# Writing


def _folio_account(session: Session, folio: CasFolio, now: datetime) -> Account | str:
    """The folio's account, made when none is on file, or why which one it is cannot be told.
    A folio entered by hand may carry the number with spaces and the AMC by another name.
    """
    numbered = [
        account
        for account in session.scalars(select(Account).where(Account.kind == AccountKind.FOLIO))
        if "".join(account.number.split()) == folio.number
    ]
    unclear = [a for a in numbered if amcs.same(a.institution, folio.amc) is None]
    if unclear:
        return (
            f"A folio numbered {folio.number} is on file under {unclear[0].institution}, which "
            f"may or may not be {folio.amc}. Rename its AMC on Portfolio to the statement's, or "
            "to another fund house's, to import the statement."
        )
    same = [a for a in numbered if amcs.same(a.institution, folio.amc)]
    if len(same) > 1:
        return (
            f"{len(same)} folios numbered {folio.number} are on file under names for "
            f"{folio.amc}. Delete or merge the extra one on Portfolio to import the statement."
        )
    if same:
        return same[0]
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


def _earlier_target(plan: Plan, existing: list[Transaction], period_from: date) -> str | None:
    """Why a reversal may cancel a purchase an earlier statement stored before this one starts,
    rather than the one in this statement it was matched with."""
    for reversal in plan.reversed:
        if any(
            row.type is _REVERSIBLE
            and row.trade_date < period_from
            and (row.quantity, row.amount) == (reversal.quantity, reversal.amount)
            for row in existing
        ):
            return (
                f"The reversal on {day_text(reversal.on)} matches a purchase in this statement "
                f"and one an earlier statement stored before {day_text(period_from)}, so which "
                "one it cancels cannot be told."
            )
    return None


def _reordered(rows: list[Planned], stored: dict[str, Transaction]) -> str | None:
    """Why the ledger would take one day's acquisitions in another order than the statement lists
    them. FIFO takes a day's acquisitions by id, so a stored row comes before a new one; the order
    matters only when their costs per unit differ.
    """
    by_day: dict[date, list[Planned]] = {}
    for row in rows:
        if row.type in _ACQUIRE.values():
            by_day.setdefault(row.on, []).append(row)
    for day, listed in sorted(by_day.items()):
        first = listed[0]
        if all(
            (row.amount + row.fees) * first.quantity == (first.amount + first.fees) * row.quantity
            for row in listed
        ):
            continue
        ledger = sorted(
            listed,
            key=lambda row: (0, stored[row.key].id) if row.key in stored else (1, row.index),
        )
        if [row.key for row in ledger] != [row.key for row in listed]:
            return (
                f"The statement lists the units bought on {day_text(day)} in another order than "
                "the ledger would hold them, and they cost different amounts per unit, so a "
                "later sale would take other units. This needs review: the import cannot "
                "reorder stored rows."
            )
    return None


def _content(folio: CasFolio, cas: CasScheme, amfi_code: int) -> tuple[Any, ...]:
    """What a section would write and check, so two sections of one holding can be compared."""
    plan = plan_rows(cas)
    return (
        cas.opening,
        cas.closing,
        cas.closing_calculated,
        cas.warnings,
        tuple(plan.reasons),
        tuple(
            (row.key, row.type, row.on, row.quantity, row.price, row.amount, row.fees, row.stt_paid)
            for row in keyed(plan, folio.number, amfi_code)
        ),
    )


# Registrar labels as casparser's scheme lookup maps them, so KFintech is Karvy.
_REGISTRARS = {"FTAMIL": "FRANKLIN", "KFINTECH": "KARVY"}


@dataclass(frozen=True)
class _Section:
    place: tuple[int, int]
    amc: str
    number: str
    isin: str | None
    # The fund houses of every stored scheme that lists the printed ISIN, since AMFI may list one
    # ISIN under more than one scheme, leaving out those the section's own AMC rules out.
    isin_houses: frozenset[str]
    amfi_codes: frozenset[int]
    registrar: tuple[str, str] | None
    # The stored scheme the section names, and both its ISINs.
    scheme: int | None
    scheme_isins: frozenset[str]
    read: tuple[int, tuple[Any, ...]] | None


def _same_holding(one: _Section, two: _Section) -> bool:
    """Whether two sections identify one holding: one folio, naming one stored scheme, or one
    printed ISIN or a printed ISIN that is either ISIN of the scheme the other names, or, under
    one AMC, one AMFI code or registrar code. The ISIN tie holds for a heading that failed its
    checks too, so it still blocks the holding it prints. Under an AMC that may or may not be the
    same, it holds only when, for each heading that prints it, the fund houses listing it that the
    heading may be are at most one. A registrar code alone does not tie two headings that print
    different ISINs, since a registrar may give a scheme's plans or options one code.
    """
    if one.number != two.number:
        return False
    if one.scheme is not None and one.scheme == two.scheme:
        return True
    amc = amcs.same(one.amc, two.amc)
    if amc is False:
        return False
    # Under such an AMC an ISIN ties only when each heading that prints it may be just one of
    # the fund houses listing it, so one side's confirmed house does not narrow the other's.
    one_clear = amc is True or len(one.isin_houses) <= 1
    two_clear = amc is True or len(two.isin_houses) <= 1
    if one.isin is not None and one.isin == two.isin and one_clear and two_clear:
        return True
    if one.isin is not None and one.isin in two.scheme_isins and one_clear:
        return True
    if two.isin is not None and two.isin in one.scheme_isins and two_clear:
        return True
    # A code alone under an AMC that may or may not be the same could join two fund houses.
    if amc is not True:
        return False
    if one.amfi_codes & two.amfi_codes:
        return True
    differ = one.isin is not None and two.isin is not None and one.isin != two.isin
    return one.registrar is not None and one.registrar == two.registrar and not differ


def _repeated(session: Session, statement: CasStatement) -> dict[tuple[int, int], str]:
    """Why a section is blocked because other sections of the statement identify the same
    holding, keyed by the folio's and the scheme's place. Sections tied directly or through a
    third are one holding. It imports once only when every section names the same stored scheme
    and reads the same: the second finds the first one's rows stored. Otherwise every section is
    blocked, so which one the import meets first does not matter.
    """
    sections = []
    for f, folio in enumerate(statement.folios):
        for s, cas in enumerate(folio.schemes):
            found = resolve(session, cas, folio.amc)
            scheme = found if isinstance(found, Scheme) else None
            code = "".join(cas.rta_code.split()).upper()
            rta = "".join(cas.rta.split()).upper()
            sections.append(
                _Section(
                    place=(f, s),
                    amc=folio.amc,
                    number="".join(folio.number.split()),
                    isin=cas.isin,
                    isin_houses=frozenset(
                        amcs.key(house)
                        for house in session.scalars(
                            select(Scheme.amc).where(
                                or_(
                                    Scheme.isin_payout_or_growth == cas.isin,
                                    Scheme.isin_reinvestment == cas.isin,
                                )
                            )
                        )
                        if amcs.same(folio.amc, house) is not False
                    )
                    if cas.isin is not None
                    else frozenset(),
                    # The stored scheme's code too, since two sections that name one scheme
                    # write one holding.
                    amfi_codes=frozenset(
                        number
                        for number in (cas.amfi_code, scheme.amfi_code if scheme else None)
                        if number is not None
                    ),
                    registrar=(_REGISTRARS.get(rta, rta), code) if code else None,
                    scheme=scheme.id if scheme else None,
                    scheme_isins=frozenset(
                        isin
                        for isin in (
                            (scheme.isin_payout_or_growth, scheme.isin_reinvestment)
                            if scheme
                            else ()
                        )
                        if isin is not None
                    ),
                    read=(scheme.id, _content(folio, cas, scheme.amfi_code)) if scheme else None,
                )
            )
    parent = list(range(len(sections)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, one in enumerate(sections):
        for j in range(i + 1, len(sections)):
            if _same_holding(one, sections[j]):
                parent[root(j)] = root(i)
    holdings: dict[int, list[_Section]] = {}
    for i, section in enumerate(sections):
        holdings.setdefault(root(i), []).append(section)
    refused = {}
    for tied in holdings.values():
        if len(tied) < 2:
            continue
        reads = [section.read for section in tied]
        if any(read is None for read in reads):
            why = "one of them cannot be checked"
        elif len({read[0] for read in reads if read is not None}) > 1:
            why = "they name different schemes"
        elif len(set(reads)) > 1:
            why = "the lists differ"
        else:
            continue
        for section in tied:
            refused[section.place] = (
                f"The statement lists this scheme {len(tied)} times in folio {section.number}, "
                f"and {why}, so which one is right cannot be told. Nothing of it is written."
            )
    return refused


def _settle(
    session: Session,
    statement: CasStatement,
    folio: CasFolio,
    cas: CasScheme,
    period_to: date,
    now: datetime,
    repeated: str | None = None,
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
        keys: tuple[str, ...] = (),
        account_id: int | None = None,
        named: bool = True,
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
            keys=keys,
            account_id=account_id,
            named=named,
        )

    period_from = statement.period_from
    reasons = list(plan.reasons)
    outside = [
        row
        for row in cas.rows
        if row.on > period_to or (period_from is not None and row.on < period_from)
    ]
    if outside:
        since = "" if period_from is None else f"from {day_text(period_from)} "
        reasons.append(
            f"The row on {day_text(outside[0].on)} falls outside the statement's period, "
            f"{since}to {day_text(period_to)}."
        )
    reasons += list(cas.warnings)
    if repeated is not None:
        reasons.append(repeated)
    if cas.closing_calculated != cas.closing:
        reasons.append(
            f"Its rows add up to {_plain(cas.closing_calculated)} units but the statement closes "
            f"at {_plain(cas.closing)}, so a row is missing or misread."
        )

    savepoint = session.begin_nested()
    found = resolve(session, cas, folio.amc)
    if isinstance(found, str):
        savepoint.rollback()
        return outcome(Verdict.BLOCKED, reasons=[found, *reasons], named=False)
    if reasons:
        savepoint.rollback()
        return outcome(Verdict.BLOCKED, reasons=reasons, amfi_code=found.amfi_code)

    account = _folio_account(session, folio, now)
    if isinstance(account, str):
        savepoint.rollback()
        return outcome(Verdict.BLOCKED, reasons=[account], amfi_code=found.amfi_code)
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
    # Every row an earlier statement stored inside this one's period must be in it again. One
    # that is not was corrected, or reversed later, and needs review rather than a second copy.
    keys = {row.key for row in rows}
    if period_from is None:
        if existing:
            return blocked(
                "The statement's start date cannot be read, so the rows an earlier statement "
                "stored cannot be compared with it."
            )
        missing = []
    else:
        missing = sorted(
            (
                row
                for row in existing
                if period_from <= row.trade_date <= period_to and row.source_ref not in keys
            ),
            key=lambda row: (row.trade_date, row.id),
        )
    reordered = _reordered(rows, stored)
    if reordered is not None:
        return blocked(reordered)
    if missing and period_from is not None:
        first = missing[0]
        return blocked(
            f"{len(missing)} row(s) an earlier statement stored between {day_text(period_from)} "
            f"and {day_text(period_to)} are not in this one, the first a "
            f"{first.type.value.replace('_', ' ')} on {day_text(first.trade_date)}. The "
            "statement corrects or reverses a stored row, which needs review: the import "
            "cannot change a stored row."
        )
    if period_from is not None:
        earlier = _earlier_target(plan, existing, period_from)
        if earlier is not None:
            return blocked(earlier)
    if cas.opening != 0:
        if period_from is None:
            return blocked(
                f"It opens with {_plain(cas.opening)} units and the statement's start date "
                "cannot be read."
            )
        before = _units_on(existing, period_from, before=True)
        if before != cas.opening:
            return blocked(
                f"It opens with {_plain(cas.opening)} units on {day_text(period_from)}, "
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
            Verdict.ALREADY_IMPORTED,
            on_file=len(rows),
            held=held,
            amfi_code=found.amfi_code,
            # A folio account made inside the savepoint is gone with it.
            account_id=account.id if existing else None,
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
        keys=tuple(row.key for row in new),
        account_id=account.id,
    )


def _folio_accounts(session: Session, number: str, amc: str) -> list[int]:
    """The folio accounts the statement's folio may be: its number, under a name that is or may
    be the same fund house.
    """
    return [
        account.id
        for account in session.scalars(
            select(Account).where(Account.kind == AccountKind.FOLIO).order_by(Account.id)
        )
        if "".join(account.number.split()) == number
        and amcs.same(account.institution, amc) is not False
    ]


def _details(
    session: Session, result_outcomes: tuple[Outcome, ...], statement: CasStatement
) -> dict[str, Any]:
    """What the import page lists, and the holdings the import reconciled, with the closing units
    it confirmed, or blocked, by account id and AMFI code, which the fund advice reads
    (`cas/status.py`). A blocked scheme names every folio account it may be, and its AMFI code
    only when the scheme could be named. `folios` is every folio account the statement covers,
    read from the statement itself, so a folio whose only scheme is empty still counts, and
    `folio_numbers` names each by AMC and number, for a folio account made after the import.
    """
    return {
        "folios": sorted(
            {
                account_id
                for folio in statement.folios
                for account_id in _folio_accounts(session, folio.number, folio.amc)
            }
        ),
        "folio_numbers": sorted({(folio.amc, folio.number) for folio in statement.folios}),
        "blocked": [
            {
                "amc": o.amc,
                "name": o.name,
                "reasons": list(o.reasons),
                "account_ids": _folio_accounts(session, o.folio, o.amc),
                "amfi_code": o.amfi_code if o.named else None,
            }
            for o in result_outcomes
            if o.verdict is Verdict.BLOCKED
        ],
        "reconciled": [
            {"account_id": o.account_id, "amfi_code": o.amfi_code, "units": _plain(o.closing)}
            for o in result_outcomes
            if o.verdict is not Verdict.BLOCKED and o.account_id is not None
        ],
        "notes": [note for o in result_outcomes for note in o.notes],
        "warnings": list(statement.warnings),
    }


def plan_digest(statement: CasStatement, outcomes: tuple[Outcome, ...]) -> str:
    """SHA-256 of the statement and of each scheme's verdict, reasons and the rows it writes."""
    plan = [
        statement.digest,
        list(statement.warnings),
        [
            [
                o.amc,
                o.folio,
                o.name,
                o.isin,
                o.amfi_code,
                o.verdict.value,
                o.rows,
                o.added,
                o.on_file,
                _plain(o.closing),
                None if o.held is None else _plain(o.held),
                list(o.reasons),
                list(o.notes),
                list(o.keys),
            ]
            for o in outcomes
        ],
    ]
    return hashlib.sha256(json.dumps(plan, ensure_ascii=False).encode()).hexdigest()


def import_statement(
    session: Session,
    statement: CasStatement,
    *,
    now: datetime,
    check_only: bool = False,
    expected: str | None = None,
) -> CasImportResult:
    """Import the statement in the caller's transaction, or with `check_only` say what an import
    would do and write nothing. Raises `CasImportRefusedError` before anything is written when
    the statement as a whole cannot be used. With `expected`, a check's `plan_digest`, raises
    `CasPlanChangedError` and writes nothing unless the import would do exactly what the check
    said, against the book as it is now.
    """
    period_to = statement.period_to
    if period_to is None:
        raise CasImportRefusedError(
            "The statement's period cannot be read, so no row can be dated."
        )
    if statement.period_from is not None and statement.period_from > period_to:
        raise CasImportRefusedError(
            f"The statement's period runs from {day_text(statement.period_from)} to "
            f"{day_text(period_to)}, so it ends before it starts."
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
        refused = _repeated(session, statement)
        settled = [
            _settle(session, statement, folio, scheme, period_to, now, refused.get((f, s)))
            for f, folio in enumerate(statement.folios)
            for s, scheme in enumerate(folio.schemes)
        ]
    except BaseException:
        whole.rollback()
        raise
    outcomes = tuple(sorted(settled, key=lambda o: (o.amc, o.name, o.folio)))
    digest = plan_digest(statement, outcomes)
    import_id = None
    if expected is not None and expected != digest:
        whole.rollback()
        raise CasPlanChangedError(
            "What the import would do differs from the check, because the statement or the "
            "book changed since. Check it again before importing."
        )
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
            details=_details(session, outcomes, statement),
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
        plan_digest=digest,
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
