"""What the Import screen reads and changes: accounts, manual transactions and corporate
actions entered by hand, and the instruments and schemes a transaction can name.

Every change runs in one database transaction with the lot rebuild it causes, and is refused
whole, with the reason, when it would leave a holding's ledger not adding up.
"""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import ColumnElement, exists, func, or_, select

from alphapulse.http_body import problems
from alphapulse.instruments import listings
from alphapulse.ledger import accounts, actions, payouts, transactions
from alphapulse.ledger.errors import InvalidEntryError, LedgerRefusedError, NotFoundError
from alphapulse.ledger.payouts import PayoutEntry
from alphapulse.ledger.transactions import Entry, InstrumentRef, SchemeRef
from alphapulse.models import (
    Account,
    CashFlow,
    CorporateAction,
    Instrument,
    PriceBar,
    RawArtifact,
    Scheme,
    SchemeTaxClassification,
    Transaction,
    UpstoxInstrument,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CorporateActionType,
    SchemePlan,
    Source,
    Timeframe,
    TransactionType,
    UpstoxSegment,
)
from alphapulse.screen_api import Exact
from alphapulse.system_api import Db, IstDatetime, Now

router = APIRouter(prefix="/api", tags=["ledger"])

SEARCH_LIMIT = 20
# A plain decimal, so a quantity or price never passes through a binary float on the way in.
DecimalText = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=40, pattern=r"^\d+(\.\d+)?$")
]
NameText = Annotated[str, StringConstraints(max_length=400)]
NoteText = Annotated[str, StringConstraints(max_length=4000)]
Isin = Annotated[str, StringConstraints(pattern=r"^IN[A-Z0-9]{10}$")]


def _guard[T](write: Callable[[], T]) -> T:
    try:
        return write()
    except NotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except LedgerRefusedError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    except InvalidEntryError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None


class LedgerAccountOut(BaseModel):
    id: int
    kind: AccountKind
    institution: str = Field(description="The broker of a demat, the AMC of a folio.")
    number: str = Field(description="Kushagra's label for a demat, the folio number.")
    transactions: int


class LedgerAccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: AccountKind
    institution: NameText
    number: NameText


class LedgerAccountRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    institution: NameText | None = Field(default=None, description="Unchanged when not given.")
    number: NameText | None = Field(default=None, description="Unchanged when not given.")


class LedgerTransactionOut(BaseModel):
    id: int
    account_id: int
    isin: str | None
    amfi_code: int | None
    label: str = Field(description="The symbol of a share or ETF, the name of a scheme.")
    type: TransactionType
    trade_date: date
    quantity: Exact
    price: Exact
    amount: Exact = Field(description="Quantity times price, rounded half to even to 4 places.")
    fees: Exact
    stt_paid: bool
    note: str | None
    source: Source
    editable: bool = Field(description="Entered by hand, so it can be edited or deleted here.")


class EntryFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: TransactionType
    trade_date: date
    quantity: DecimalText = Field(
        description="Units, at most 6 places; whole for a share, except a sell of the part of "
        "a share a bonus or demerger allotted."
    )
    price: DecimalText = Field(description="Rupees a unit, at most 8 places.")
    fees: DecimalText = Field(
        description="Brokerage, exchange and SEBI charges, stamp duty and GST, at most 4 places. "
        "Not STT, which the Act does not let you deduct. Added to a buy's cost, taken off a "
        "sell's proceeds."
    )
    stt_paid: bool
    note: NoteText | None = Field(default=None, description="Trimmed, up to 500 characters.")

    def entry(self) -> Entry:
        return Entry(
            type=self.type,
            trade_date=self.trade_date,
            quantity=Decimal(self.quantity),
            price=Decimal(self.price),
            fees=Decimal(self.fees),
            stt_paid=self.stt_paid,
            note=self.note,
        )


class LedgerTransactionIn(EntryFields):
    account_id: int
    isin: Isin | None = Field(default=None, description="A share or ETF. Give this or amfi_code.")
    amfi_code: int | None = Field(default=None, description="A mutual fund scheme.")

    @model_validator(mode="after")
    def one_target(self) -> "LedgerTransactionIn":
        if (self.isin is None) == (self.amfi_code is None):
            raise ValueError("give exactly one of isin and amfi_code")
        return self


class PayoutFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paid_on: date = Field(description="The day the payout was paid.")
    amount: DecimalText = Field(
        description="The gross payout declared on the units or shares held, at most 4 places."
    )
    tds: DecimalText = Field(
        default="0", description="Tax deducted at source from it, at most 4 places."
    )

    def entry(self) -> PayoutEntry:
        return PayoutEntry(self.paid_on, Decimal(self.amount), Decimal(self.tds))


class PayoutIn(PayoutFields):
    account_id: int
    isin: Isin | None = Field(default=None, description="A share or ETF. Give this or amfi_code.")
    amfi_code: int | None = Field(default=None, description="A mutual fund scheme.")

    @model_validator(mode="after")
    def one_target(self) -> "PayoutIn":
        if (self.isin is None) == (self.amfi_code is None):
            raise ValueError("give exactly one of isin and amfi_code")
        return self


class PayoutOut(BaseModel):
    id: int
    account_id: int
    isin: str | None
    amfi_code: int | None
    label: str = Field(description="The symbol of a share or ETF, the name of a scheme.")
    paid_on: date
    amount: Exact = Field(description="Gross, before TDS.")
    tds: Exact
    received: Exact = Field(description="The amount less the TDS.")
    source: Source
    editable: bool = Field(description="Entered by hand, so it can be edited or deleted here.")


class LedgerInstrumentOut(BaseModel):
    isin: str
    symbol: str | None
    name: str
    asset_class: AssetClass
    has_bars: bool = Field(description="Daily bars are stored, so the holding has a close.")


class LedgerSchemeOut(BaseModel):
    amfi_code: int
    name: str
    amc: str
    plan: SchemePlan | None
    option: str | None
    category: str | None
    tax_class: str | None = Field(description="Its tax class, Kushagra's override first.")


class LedgerActionOut(BaseModel):
    id: int
    isin: str
    label: str
    type: CorporateActionType
    ex_date: date
    ratio_from: int
    ratio_to: int
    child_isin: str | None = Field(
        description="For a demerger, the share of the company that left, allotted to holders."
    )
    child_label: str | None
    cost_share_percent: Exact | None = Field(
        description="For a demerger, the percent of each lot's cost that moved to those shares."
    )
    confirmed_at: IstDatetime | None
    source: Source
    raw_artifact_id: int | None = Field(
        description="The Upstox response or uploaded NSE file that stated the same action, when "
        "it matched one."
    )
    matched_source: Source | None = Field(description="Where `raw_artifact_id` came from.")


class LedgerActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    isin: Isin
    type: CorporateActionType
    ex_date: date
    ratio_from: int = Field(description="For every this many shares held...")
    ratio_to: int = Field(
        description="...a split leaves this many in their place, a bonus adds this many, and a "
        "demerger allots this many shares of the company that left."
    )
    child_isin: Isin | None = Field(
        default=None, description="A demerger's only: the share of the company that left."
    )
    cost_share_percent: DecimalText | None = Field(
        default=None,
        description="A demerger's only: the percent of the cost of acquisition that moves to "
        "the new shares, as the company's notice states it, above 0 and below 100 with at most "
        "4 places.",
    )


class ListedSplitBonusOut(BaseModel):
    type: CorporateActionType
    ex_date: date
    ratio_from: int
    ratio_to: int
    source: Source = Field(description="`upstox` for Upstox's feed, `nse_file` for an upload.")
    announced_on: date | None = Field(description="Upstox's announcement date; a file has none.")
    record_date: date | None
    details: str = Field(description="Upstox's details, or the purpose as the file states it.")
    known_from: IstDatetime
    raw_artifact_id: int
    entered_id: int | None = Field(description="The ledger action that matches it, if any.")
    dispute: str | None = Field(description="How its sources disagree, when they do.")


def _account_out(db: Db, row: Account) -> LedgerAccountOut:
    count = db.scalar(
        select(func.count()).select_from(Transaction).where(Transaction.account_id == row.id)
    )
    return LedgerAccountOut(
        id=row.id,
        kind=row.kind,
        institution=row.institution,
        number=row.number,
        transactions=count or 0,
    )


def _transaction_out(db: Db, row: Transaction) -> LedgerTransactionOut:
    target = transactions.target_of(db, row)
    is_share = isinstance(target, Instrument)
    return LedgerTransactionOut(
        id=row.id,
        account_id=row.account_id,
        isin=target.isin if isinstance(target, Instrument) else None,
        amfi_code=target.amfi_code if isinstance(target, Scheme) else None,
        label=(target.symbol or target.name) if isinstance(target, Instrument) else target.name,
        type=row.type,
        trade_date=row.trade_date,
        quantity=row.quantity.normalize() if is_share else row.quantity,
        price=row.price,
        amount=row.amount,
        fees=row.fees,
        stt_paid=row.stt_paid,
        note=row.note,
        source=row.source,
        editable=row.source is Source.MANUAL,
    )


def _action_out(db: Db, row: CorporateAction) -> LedgerActionOut:
    instrument = db.get_one(Instrument, row.instrument_id)
    child = None if row.child_instrument_id is None else db.get(Instrument, row.child_instrument_id)
    return LedgerActionOut(
        id=row.id,
        isin=instrument.isin,
        label=instrument.symbol or instrument.name,
        type=row.type,
        ex_date=row.ex_date,
        ratio_from=row.ratio_from,
        ratio_to=row.ratio_to,
        child_isin=None if child is None else child.isin,
        child_label=None if child is None else child.symbol or child.name,
        cost_share_percent=None
        if row.cost_share_percent is None
        else row.cost_share_percent.normalize(),
        confirmed_at=row.confirmed_at,
        source=row.source,
        raw_artifact_id=row.raw_artifact_id,
        matched_source=None
        if row.raw_artifact_id is None
        else db.get_one(RawArtifact, row.raw_artifact_id).source,
    )


def _payout_out(db: Db, row: CashFlow) -> PayoutOut:
    target = payouts.target_of(db, row)
    return PayoutOut(
        id=row.id,
        account_id=row.account_id,
        isin=target.isin if isinstance(target, Instrument) else None,
        amfi_code=target.amfi_code if isinstance(target, Scheme) else None,
        label=(target.symbol or target.name) if isinstance(target, Instrument) else target.name,
        paid_on=row.paid_on,
        amount=row.amount,
        tds=row.tds,
        received=row.amount - row.tds,
        source=row.source,
        editable=row.source is Source.MANUAL,
    )


def _instrument(db: Db, isin: str) -> Instrument:
    found = listings.by_isin(db, isin)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No instrument has the ISIN {isin}.")
    return found


@router.get("/accounts")
def list_accounts(db: Db) -> list[LedgerAccountOut]:
    """Every demat account and folio, demat first."""
    rows = db.scalars(select(Account).order_by(Account.kind, Account.institution, Account.id))
    return [_account_out(db, row) for row in rows]


@router.post("/accounts", responses=problems(409, 422))
def create_account(body: LedgerAccountIn, db: Db, now: Now) -> LedgerAccountOut:
    """A demat (broker and a label of Kushagra's choosing) or a folio (AMC and folio number).
    No password, PIN or login is ever asked for or stored. Audited as `account_create`.
    """
    row = _guard(
        lambda: accounts.create_account(db, body.kind, body.institution, body.number, now=now)
    )
    db.commit()
    return _account_out(db, row)


@router.patch("/accounts/{account_id}", responses=problems(404, 409, 422))
def rename_account(
    account_id: int, body: LedgerAccountRenameIn, db: Db, now: Now
) -> LedgerAccountOut:
    """Rename an account. Its kind stays. Audited as `account_rename` with before and after."""
    row = _guard(
        lambda: accounts.rename_account(
            db, account_id, institution=body.institution, number=body.number, now=now
        )
    )
    db.commit()
    return _account_out(db, row)


@router.get("/transactions")
def list_transactions(
    db: Db, account_id: Annotated[int | None, Query()] = None
) -> list[LedgerTransactionOut]:
    """Every transaction, or one account's, newest trade date first."""
    query = select(Transaction).order_by(Transaction.trade_date.desc(), Transaction.id.desc())
    if account_id is not None:
        query = query.where(Transaction.account_id == account_id)
    return [_transaction_out(db, row) for row in db.scalars(query)]


@router.post("/transactions", responses=problems(404, 409, 422))
def add_transaction(body: LedgerTransactionIn, db: Db, now: Now) -> LedgerTransactionOut:
    """Enter a buy, sell, switch or dividend reinvestment by hand. A share or ETF goes in a
    demat and is bought or sold in whole units; a scheme goes in a folio. The amount is quantity
    times price. The holding's lots are rebuilt in the same transaction, and a sell beyond what
    they hold on its date is refused with the engine's reason. Audited as `transaction_add`.
    """
    target: InstrumentRef | SchemeRef = (
        InstrumentRef(body.isin) if body.isin is not None else SchemeRef(body.amfi_code or 0)
    )
    row = _guard(
        lambda: transactions.add_transaction(db, body.account_id, target, body.entry(), now=now)
    )
    db.commit()
    return _transaction_out(db, row)


@router.put("/transactions/{transaction_id}", responses=problems(404, 409, 422))
def edit_transaction(
    transaction_id: int, body: EntryFields, db: Db, now: Now
) -> LedgerTransactionOut:
    """Replace a manual transaction's type, date, quantity, price, fees, STT flag and note. Its
    account and what it holds stay. Refused when the rebuilt lots would leave any sell beyond
    what they hold. Audited as `transaction_edit`; the same values again change nothing.
    """
    row = _guard(lambda: transactions.edit_transaction(db, transaction_id, body.entry(), now=now))
    db.commit()
    return _transaction_out(db, row)


@router.delete(
    "/transactions/{transaction_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=problems(404, 409),
)
def delete_transaction(transaction_id: int, db: Db, now: Now) -> Response:
    """Delete a manual transaction and rebuild its holding's lots. Refused when a sell needed
    its units. Audited as `transaction_delete`.
    """
    _guard(lambda: transactions.delete_transaction(db, transaction_id, now=now))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/payouts")
def list_payouts(db: Db, account_id: Annotated[int | None, Query()] = None) -> list[PayoutOut]:
    """Every dividend and IDCW payout, or one account's, newest payment first."""
    return [_payout_out(db, row) for row in payouts.payouts(db, account_id)]


@router.post("/payouts", responses=problems(404, 409, 422))
def add_payout(body: PayoutIn, db: Db, now: Now) -> PayoutOut:
    """Enter an IDCW payout on a scheme in a folio, or a dividend on a share or ETF in a demat:
    the date, the gross amount and the TDS deducted. The holding needs a transaction on or before
    the date. XIRR counts the gross amount as money out. Audited as `payout_add`.
    """
    target: InstrumentRef | SchemeRef = (
        InstrumentRef(body.isin) if body.isin is not None else SchemeRef(body.amfi_code or 0)
    )
    row = _guard(lambda: payouts.add_payout(db, body.account_id, target, body.entry(), now=now))
    db.commit()
    return _payout_out(db, row)


@router.put("/payouts/{payout_id}", responses=problems(404, 409, 422))
def edit_payout(payout_id: int, body: PayoutFields, db: Db, now: Now) -> PayoutOut:
    """Replace a manual payout's date, amount and TDS. Its account and holding stay. Audited as
    `payout_edit`; the same values again change nothing.
    """
    row = _guard(lambda: payouts.edit_payout(db, payout_id, body.entry(), now=now))
    db.commit()
    return _payout_out(db, row)


@router.delete(
    "/payouts/{payout_id}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(404, 409)
)
def delete_payout(payout_id: int, db: Db, now: Now) -> Response:
    """Delete a manual payout. Audited as `payout_delete`."""
    _guard(lambda: payouts.delete_payout(db, payout_id, now=now))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/ledger/instruments")
def search_instruments(
    db: Db, q: Annotated[str, Query(min_length=1, max_length=40)]
) -> list[LedgerInstrumentOut]:
    """Shares and ETFs a transaction can name, matching the symbol, name or ISIN: every
    instrument (Nifty 500 members, tracked ETFs, watched names) and every share, REIT or InvIT
    Upstox lists. At most 20, symbols first.
    """
    pattern = f"%{q.strip()}%"
    has_bars = exists().where(
        PriceBar.instrument_id == Instrument.id, PriceBar.timeframe == Timeframe.DAY
    )
    known = db.execute(
        select(Instrument, has_bars)
        .where(
            or_(
                Instrument.symbol.ilike(pattern),
                Instrument.name.ilike(pattern),
                Instrument.isin.ilike(pattern),
            )
        )
        .order_by(Instrument.symbol)
        .limit(SEARCH_LIMIT)
    ).all()
    found = [
        LedgerInstrumentOut(
            isin=row.isin,
            symbol=row.symbol,
            name=row.name,
            asset_class=row.asset_class,
            has_bars=bars,
        )
        for row, bars in known
    ]
    if len(found) < SEARCH_LIMIT:
        shares = db.scalars(
            select(UpstoxInstrument)
            .where(
                UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
                UpstoxInstrument.removed_on.is_(None),
                UpstoxInstrument.isin.like(f"{listings.COMPANY_PREFIX}%"),
                UpstoxInstrument.series.in_(listings.SHARE_SERIES),
                ~exists().where(Instrument.isin == UpstoxInstrument.isin),
                or_(
                    UpstoxInstrument.trading_symbol.ilike(pattern),
                    UpstoxInstrument.name.ilike(pattern),
                    UpstoxInstrument.isin.ilike(pattern),
                ),
            )
            .order_by(UpstoxInstrument.trading_symbol)
            .limit(SEARCH_LIMIT - len(found))
        )
        found += [
            LedgerInstrumentOut(
                isin=listing.isin or "",
                symbol=listing.trading_symbol,
                name=listing.name,
                asset_class=AssetClass.EQUITY,
                has_bars=False,
            )
            for listing in shares
        ]
    return found


@router.get("/ledger/schemes")
def search_schemes(
    db: Db, q: Annotated[str, Query(min_length=1, max_length=80)]
) -> list[LedgerSchemeOut]:
    """AMFI schemes a transaction can name, matching the name or the AMFI code. At most 20."""
    text = q.strip()
    condition: ColumnElement[bool] = Scheme.name.ilike(f"%{text}%")
    if text.isdigit():
        condition = or_(condition, Scheme.amfi_code == int(text))
    rows = db.execute(
        select(Scheme, SchemeTaxClassification)
        .outerjoin(SchemeTaxClassification, SchemeTaxClassification.scheme_id == Scheme.id)
        .where(condition)
        .order_by(Scheme.name, Scheme.amfi_code)
        .limit(SEARCH_LIMIT)
    ).all()
    return [
        LedgerSchemeOut(
            amfi_code=scheme.amfi_code,
            name=scheme.name,
            amc=scheme.amc,
            plan=scheme.plan,
            option=scheme.option,
            category=scheme.category,
            tax_class=None
            if classification is None
            else (classification.override_class or classification.derived_class).value,
        )
        for scheme, classification in rows
    ]


@router.get("/corporate-actions")
def list_actions(
    db: Db, isin: Annotated[str | None, Query(max_length=12)] = None
) -> list[LedgerActionOut]:
    """Every split, bonus and demerger in the ledger, or one instrument's, newest ex-date
    first. A demerger is listed under the company that demerged.
    """
    query = select(CorporateAction).order_by(
        CorporateAction.ex_date.desc(), CorporateAction.id.desc()
    )
    if isin is not None:
        query = query.where(CorporateAction.instrument_id == _instrument(db, isin).id)
    return [_action_out(db, row) for row in db.scalars(query)]


@router.get("/corporate-actions/listed", responses=problems(404))
def listed_actions(db: Db, isin: Annotated[str, Query(max_length=12)]) -> list[ListedSplitBonusOut]:
    """The splits and bonuses Upstox has listed for an instrument (ex-dates in the 12 months
    before each read) or an uploaded NSE file states, each as last known, to prefill an entry
    Kushagra then confirms. A file's statement Upstox also makes is left out.
    """
    return [
        ListedSplitBonusOut(
            type=item.type,
            ex_date=item.ex_date,
            ratio_from=item.ratio_from,
            ratio_to=item.ratio_to,
            source=item.source,
            announced_on=item.announced_on,
            record_date=item.record_date,
            details=item.details,
            known_from=item.known_from,
            raw_artifact_id=item.raw_artifact_id,
            entered_id=item.entered_id,
            dispute=item.dispute,
        )
        for item in actions.listed(db, _instrument(db, isin).id)
    ]


@router.post("/corporate-actions", responses=problems(404, 409, 422))
def add_action(body: LedgerActionIn, db: Db, now: Now) -> LedgerActionOut:
    """Confirm a split, bonus or demerger by hand. It is stored confirmed and every account's
    lots of the instrument are rebuilt: a split keeps each lot's date and cost, a bonus adds
    zero-cost lots dated on the ex-date, and a demerger moves `cost_share_percent` of each
    lot's cost to a lot of `child_isin` in the same account, which keeps the lot's acquisition
    date and can be sold from the ex-date. Audited as `corporate_action_add`.
    """
    instrument = _instrument(db, body.isin)

    def add() -> CorporateAction:
        child = None
        if body.child_isin is not None:
            child = transactions.resolve_instrument(db, body.child_isin)
        share = None if body.cost_share_percent is None else Decimal(body.cost_share_percent)
        return actions.add_action(
            db,
            instrument,
            body.type,
            body.ex_date,
            body.ratio_from,
            body.ratio_to,
            now=now,
            child=child,
            cost_share_percent=share,
        )

    row = _guard(add)
    db.commit()
    return _action_out(db, row)


@router.delete(
    "/corporate-actions/{action_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=problems(404, 409),
)
def delete_action(action_id: int, db: Db, now: Now) -> Response:
    """Remove a split, bonus or demerger entered by hand and rebuild the lots without it, in
    both companies for a demerger. Refused when a later sell needed the units it added. Audited
    as `corporate_action_delete`.
    """
    _guard(lambda: actions.delete_action(db, action_id, now=now))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
