"""The `fund_holdings` job: each month file the mutual fund consensus build writes
(`out/fund-consensus-<YYYY-MM>.json` under `Settings.mf_consensus_dir`) stored as one
`fund_month` row and its `fund_stock` rows. The only writer of those two tables.

A file whose bytes are already stored for its month writes nothing. A corrected file replaces
its month whole. A month whose file is deleted stays stored.
"""

import hashlib
import logging
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    ValidationError,
    model_validator,
)
from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from alphapulse.jobs.job import JobContext
from alphapulse.ledger.errors import InvalidEntryError, NotFoundError
from alphapulse.ledger.transactions import resolve_instrument
from alphapulse.models import FundMonth, FundStock
from alphapulse.picks import method
from alphapulse.settings import Settings

log = logging.getLogger(__name__)

FILE_GLOB = "fund-consensus-*.json"


def _first_day(value: object) -> object:
    if isinstance(value, str):
        found = re.fullmatch(r"(\d{4})-(\d{2})", value)
        if found is None:
            raise ValueError("a month is written YYYY-MM")
        return date(int(found[1]), int(found[2]), 1)
    return value


MonthText = Annotated[date, BeforeValidator(_first_day)]
Figure = Annotated[Decimal, Field(ge=0)]


class MonthFileError(ValueError):
    """The file cannot be trusted as a month of fund holdings. Names the file and the reason."""


class _Row(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    isin: Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")]
    name: Annotated[str, Field(min_length=1)]
    industry: str
    foreign: bool
    total_weight_pct: Figure
    schemes: NonNegativeInt
    amcs: NonNegativeInt
    value_crore: Figure
    share_pct: Figure
    added: NonNegativeInt
    increased: NonNegativeInt
    reduced: NonNegativeInt
    removed: NonNegativeInt
    previous_total_weight_pct: Figure | None
    previous_schemes: NonNegativeInt | None


class _MonthFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: Literal[1]
    month: MonthText
    previous_month: MonthText | None
    schemes_read: PositiveInt
    schemes_expected: PositiveInt
    schemes_compared: NonNegativeInt
    stocks: list[_Row]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.previous_month is not None and self.previous_month >= self.month:
            raise ValueError("previous_month must be before month")
        if (self.previous_month is None) != (self.schemes_compared == 0):
            raise ValueError("schemes are compared exactly when there is a previous month")
        isins = [row.isin for row in self.stocks]
        if len(set(isins)) != len(isins):
            raise ValueError("an ISIN is listed twice")
        held = sum(
            1
            for row in self.stocks
            if not row.foreign and row.schemes > 0 and row.total_weight_pct > 0
        )
        if held < method.LIST_SIZE:
            raise ValueError(
                f"only {held} Indian stocks are held with a weight, fewer than {method.LIST_SIZE}"
            )
        compared = self.previous_month is not None
        if any(
            (row.previous_total_weight_pct is not None) != compared
            or (row.previous_schemes is not None) != compared
            for row in self.stocks
        ):
            raise ValueError("previous figures are given exactly when there is a previous month")
        return self


def _read(path: Path) -> tuple[_MonthFile, str]:
    raw = path.read_bytes()
    try:
        parsed = _MonthFile.model_validate_json(raw)
    except ValidationError as error:
        raise MonthFileError(f"{path.name} is not a fund holdings month: {error}") from None
    if path.name != f"fund-consensus-{parsed.month:%Y-%m}.json":
        raise MonthFileError(f"{path.name} holds {parsed.month:%Y-%m}, not the month it names")
    return parsed, hashlib.sha256(raw).hexdigest()


def _resolve_list(session: Session, parsed: _MonthFile, sha: str, now: datetime) -> None:
    """Gives each stock down to the exit rank an instrument when Upstox lists it, so the daily
    bars job prices a pick outside the Nifty 500.
    """
    month = method.Month(
        parsed.month,
        parsed.previous_month,
        parsed.schemes_read,
        parsed.schemes_expected,
        parsed.schemes_compared,
        now,
        sha,
    )
    stocks = [
        method.Stock(
            isin=row.isin,
            name=row.name,
            industry=row.industry,
            foreign=row.foreign,
            total_weight_pct=row.total_weight_pct,
            schemes=row.schemes,
            amcs=row.amcs,
            value_crore=row.value_crore,
            share_pct=row.share_pct,
            changes=method.Changes(row.added, row.increased, row.reduced, row.removed),
            previous_total_weight_pct=row.previous_total_weight_pct,
            previous_schemes=row.previous_schemes,
            instrument_id=None,
            symbol=None,
        )
        for row in parsed.stocks
    ]
    for ranked in method.consensus(month, stocks).ranked[: method.EXIT_RANK]:
        try:
            resolve_instrument(session, ranked.stock.isin)
        except (NotFoundError, InvalidEntryError) as error:
            log.info(
                "fund pick has no instrument",
                extra={"isin": ranked.stock.isin, "reason": str(error)},
            )


def _covers(schemes_read: int, schemes_expected: int) -> bool:
    return schemes_read * 100 >= schemes_expected * method.MIN_COVERAGE_PCT


def ingest_file(session: Session, path: Path, now: datetime, job_run_id: int | None) -> int:
    """Stores the file's month, replacing what the month held. Returns rows written, 0 when the
    stored month already has this file's bytes. Raises MonthFileError before writing anything.
    """
    parsed, sha = _read(path)
    stored = session.get(FundMonth, parsed.month, with_for_update=True)
    if stored is not None and stored.file_sha256 == sha:
        return 0
    if (
        stored is not None
        and _covers(stored.schemes_read, stored.schemes_expected)
        and not _covers(parsed.schemes_read, parsed.schemes_expected)
    ):
        raise MonthFileError(
            f"{path.name} reads {parsed.schemes_read} of {parsed.schemes_expected} schemes, too "
            f"few to act on, and would replace a stored month that reads {stored.schemes_read} "
            f"of {stored.schemes_expected}"
        )
    session.execute(delete(FundStock).where(FundStock.month == parsed.month))
    if stored is None:
        stored = FundMonth(month=parsed.month)
        session.add(stored)
    stored.previous_month = parsed.previous_month
    stored.schemes_read = parsed.schemes_read
    stored.schemes_expected = parsed.schemes_expected
    stored.schemes_compared = parsed.schemes_compared
    stored.file_sha256 = sha
    stored.imported_at = now
    stored.job_run_id = job_run_id
    session.flush()
    session.execute(
        insert(FundStock),
        [{"month": parsed.month, **row.model_dump()} for row in parsed.stocks],
    )
    _resolve_list(session, parsed, sha, now)
    return 1 + len(parsed.stocks)


def fund_holdings(context: JobContext) -> int:
    """Ingests every month file whose bytes differ from its stored month, oldest first. The
    first file that cannot be trusted fails the run, so a bad later month never hides behind a
    good earlier one. No store set, or no file: nothing to do.
    """
    store = Settings().mf_consensus_dir
    if store is None:
        return 0
    return sum(
        ingest_file(context.session, path, context.started_at, context.run_id)
        for path in sorted((store / "out").glob(FILE_GLOB))
    )
