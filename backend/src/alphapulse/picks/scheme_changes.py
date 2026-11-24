"""The `fund_scheme_changes` job: each change file the mutual fund consensus build writes
(`out/fund-scheme-changes-<YYYY-MM>.json` under `Settings.mf_consensus_dir`) stored as one
`fund_change_month` row, its `fund_change_stock` rows and one `fund_scheme_change` row per
compared scheme and stock. The only writer of those three tables.

A file whose bytes are already stored for its month writes nothing. A corrected file replaces
its month whole. There is no coverage floor: the month says how many schemes it compared.
"""

import hashlib
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError, model_validator
from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from alphapulse.jobs.job import JobContext
from alphapulse.models import FundChangeMonth, FundChangeStock, FundSchemeChange
from alphapulse.models.enums import SchemeChangeStatus
from alphapulse.picks.ingest import Figure, MonthText
from alphapulse.settings import Settings

FILE_GLOB = "fund-scheme-changes-*.json"

Isin = Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")]
Text = Annotated[str, Field(min_length=1)]


class ChangeFileError(ValueError):
    """The file cannot be trusted as a month of scheme changes. Names the file and the reason."""


class _Stock(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    isin: Isin
    name: Text
    industry: str
    foreign: bool


class _Change(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    isin: Isin
    status: SchemeChangeStatus
    previous_weight_pct: Figure | None
    weight_pct: Figure | None
    shares_change_pct: Decimal | None

    @model_validator(mode="after")
    def _nulls_match_status(self) -> Self:
        added = self.status is SchemeChangeStatus.ADDED
        removed = self.status is SchemeChangeStatus.REMOVED
        if (self.previous_weight_pct is None) != added:
            raise ValueError("a previous weight is given exactly when the stock was not added")
        if (self.weight_pct is None) != removed:
            raise ValueError("a weight is given exactly when the stock was not removed")
        if self.shares_change_pct is not None and (added or removed):
            raise ValueError("a share change needs the stock held in both months")
        return self


class _Scheme(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    category: Text
    amc: Text
    scheme: Text
    diversified: bool
    changes: Annotated[list[_Change], Field(min_length=1)]

    @model_validator(mode="after")
    def _one_change_per_stock(self) -> Self:
        isins = [change.isin for change in self.changes]
        if len(set(isins)) != len(isins):
            raise ValueError(f"{self.scheme} lists an ISIN twice")
        return self


class _ChangeFile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: Literal[1]
    month: MonthText
    previous_month: MonthText
    schemes_expected: PositiveInt
    amcs_not_compared: list[Text]
    stocks: list[_Stock]
    schemes: Annotated[list[_Scheme], Field(min_length=1)]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.previous_month >= self.month:
            raise ValueError("previous_month must be before month")
        isins = [stock.isin for stock in self.stocks]
        if len(set(isins)) != len(isins):
            raise ValueError("a stock is listed twice")
        keys = [(scheme.category, scheme.scheme) for scheme in self.schemes]
        if len(set(keys)) != len(keys):
            raise ValueError("a scheme is listed twice")
        unnamed = {c.isin for s in self.schemes for c in s.changes} - set(isins)
        if unnamed:
            raise ValueError(f"changes name stocks the file does not list: {sorted(unnamed)}")
        return self


def _read(path: Path) -> tuple[_ChangeFile, str]:
    raw = path.read_bytes()
    try:
        parsed = _ChangeFile.model_validate_json(raw)
    except ValidationError as error:
        raise ChangeFileError(f"{path.name} is not a month of scheme changes: {error}") from None
    if path.name != f"fund-scheme-changes-{parsed.month:%Y-%m}.json":
        raise ChangeFileError(f"{path.name} holds {parsed.month:%Y-%m}, not the month it names")
    return parsed, hashlib.sha256(raw).hexdigest()


def ingest_file(session: Session, path: Path, now: datetime, job_run_id: int | None) -> int:
    """Stores the file's month, replacing what the month held. Returns rows written, 0 when the
    stored month already has this file's bytes. Raises ChangeFileError before writing anything.
    """
    parsed, sha = _read(path)
    stored = session.get(FundChangeMonth, parsed.month, with_for_update=True)
    if stored is not None and stored.file_sha256 == sha:
        return 0
    session.execute(delete(FundChangeStock).where(FundChangeStock.month == parsed.month))
    if stored is None:
        stored = FundChangeMonth(month=parsed.month)
        session.add(stored)
    stored.previous_month = parsed.previous_month
    stored.schemes_expected = parsed.schemes_expected
    stored.schemes_compared = len(parsed.schemes)
    stored.amcs_not_compared = list(parsed.amcs_not_compared)
    stored.file_sha256 = sha
    stored.imported_at = now
    stored.job_run_id = job_run_id
    session.flush()
    session.execute(
        insert(FundChangeStock),
        [{"month": parsed.month, **stock.model_dump()} for stock in parsed.stocks],
    )
    changes = [
        {
            "month": parsed.month,
            "category": scheme.category,
            "scheme": scheme.scheme,
            "amc": scheme.amc,
            "diversified": scheme.diversified,
            **change.model_dump(),
        }
        for scheme in parsed.schemes
        for change in scheme.changes
    ]
    session.execute(insert(FundSchemeChange), changes)
    return 1 + len(parsed.stocks) + len(changes)


def fund_scheme_changes(context: JobContext) -> int:
    """Ingests every change file whose bytes differ from its stored month, oldest first. The
    first file that cannot be trusted fails the run. No store set, or no file: nothing to do.
    """
    store = Settings().mf_consensus_dir
    if store is None:
        return 0
    return sum(
        ingest_file(context.session, path, context.started_at, context.run_id)
        for path in sorted((store / "out").glob(FILE_GLOB))
    )
