"""Every stored bonus and split of a company, from Upstox's feed and from uploaded files, with
each disagreement between them kept as a dispute rather than resolved.

Upstox's statement of an action is its latest terms for each kind, ex-date and announcement
date; a file's is each `filed_action` row. Statements of one kind whose ex-dates are within
`NEAR_DAYS` of each other are taken as one action: when they all give the same ex-date and
change the share count by the same factor (`2:10` and `1:5` agree) they are that action, and
otherwise they are a dispute, which nothing reads as an action. A bonus or split repeated within
a week is not something a company does, and an ex-date a source moved by a day or two is.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.companies.eps_basis import Disputed, ShareAction
from alphapulse.models import ActionFile, FiledAction, ListedActionSnapshot
from alphapulse.models.enums import ListedAction, Source

SHARE_KINDS = (ListedAction.BONUS, ListedAction.SPLIT)
NEAR_DAYS = 7
_WHO = {Source.UPSTOX: "Upstox", Source.NSE_FILE: "an NSE file"}


@dataclass(frozen=True)
class Statement:
    """One source's statement of a bonus or split."""

    instrument_id: int
    source: Source
    action: ShareAction
    # Upstox's announcement date; a file states none.
    announced_on: date | None
    record_date: date | None
    # Upstox's details, or the purpose as the file states it.
    details: str
    # When AlphaPulse learned it: the Upstox response's time or the file's upload.
    known_from: datetime
    raw_artifact_id: int

    def text(self) -> str:
        return f"{_WHO[self.source]} lists a {self.action.text()}"


@dataclass(frozen=True)
class Dispute:
    """Statements of one action that disagree on its ex-date or its ratio."""

    statements: tuple[Statement, ...]

    @property
    def kind(self) -> ListedAction:
        return self.statements[0].action.kind

    @property
    def ex_dates(self) -> tuple[date, ...]:
        return tuple(sorted({s.action.ex_date for s in self.statements}))

    def text(self) -> str:
        ordered = sorted(
            self.statements, key=lambda s: (s.source is not Source.UPSTOX, s.action.ex_date)
        )
        said = dict.fromkeys(s.text() for s in ordered)
        return f"{'; '.join(said)}. They disagree, so none is used"

    def disputed(self) -> Disputed:
        return Disputed(self.ex_dates, self.text())


@dataclass(frozen=True)
class CompanyActions:
    """A company's bonuses and splits as agreed, and each dispute."""

    statements: tuple[Statement, ...]
    agreed: tuple[ShareAction, ...]
    disputes: tuple[Dispute, ...]


def _upstox(
    session: Session, instrument_ids: Collection[int], at: datetime | None
) -> Iterator[Statement]:
    row = ListedActionSnapshot
    latest = (
        select(
            row,
            func.row_number()
            .over(
                partition_by=(row.instrument_id, row.kind, row.ex_date, row.announced_on),
                order_by=row.known_from.desc(),
            )
            .label("rank"),
        )
        .where(row.instrument_id.in_(instrument_ids), row.kind.in_(SHARE_KINDS))
        .where(*(() if at is None else (row.known_from <= at,)))
        .subquery()
    )
    for found in session.execute(select(latest).where(latest.c.rank == 1)):
        if found.ratio_from is None or found.ratio_to is None:
            continue
        yield Statement(
            found.instrument_id,
            Source.UPSTOX,
            ShareAction(found.kind, found.ex_date, found.ratio_from, found.ratio_to),
            found.announced_on,
            found.record_date,
            found.details,
            found.known_from,
            found.raw_artifact_id,
        )


def _filed(
    session: Session, instrument_ids: Collection[int], at: datetime | None
) -> Iterator[Statement]:
    query = (
        select(FiledAction, ActionFile)
        .join(ActionFile)
        .where(FiledAction.instrument_id.in_(instrument_ids))
        .where(*(() if at is None else (ActionFile.uploaded_at <= at,)))
    )
    for filed, upload in session.execute(query):
        yield Statement(
            filed.instrument_id,
            Source.NSE_FILE,
            ShareAction(filed.kind, filed.ex_date, filed.ratio_from, filed.ratio_to),
            None,
            filed.record_date,
            filed.purpose,
            upload.uploaded_at,
            upload.raw_artifact_id,
        )


def _clusters(statements: Sequence[Statement]) -> Iterator[list[Statement]]:
    """Statements of one kind, each run of ex-dates no more than `NEAR_DAYS` apart."""
    ordered = sorted(statements, key=lambda s: (s.action.kind, s.action.ex_date))
    for _, same_kind in groupby(ordered, key=lambda s: s.action.kind):
        cluster: list[Statement] = []
        for statement in same_kind:
            if cluster and (statement.action.ex_date - cluster[-1].action.ex_date).days > NEAR_DAYS:
                yield cluster
                cluster = []
            cluster.append(statement)
        if cluster:
            yield cluster


def company_actions(statements: Sequence[Statement]) -> CompanyActions:
    """One company's statements as agreed actions and disputes."""
    agreed: list[ShareAction] = []
    disputes: list[Dispute] = []
    for cluster in _clusters(statements):
        terms = {(s.action.ex_date, s.action.factor) for s in cluster}
        if len(terms) == 1:
            # Upstox first, so the ratio kept is Upstox's way of writing it.
            agreed.append(min(cluster, key=lambda s: s.source != Source.UPSTOX).action)
        else:
            disputes.append(Dispute(tuple(cluster)))
    return CompanyActions(tuple(statements), tuple(agreed), tuple(disputes))


def read(
    session: Session,
    instrument_ids: Collection[int],
    at: datetime | None = None,
) -> Mapping[int, CompanyActions]:
    """Each company's bonuses and splits with an ex-date by `at`, as known then, or every one
    stored when `at` is None.
    """
    found: dict[int, list[Statement]] = {}
    for statement in [*_upstox(session, instrument_ids, at), *_filed(session, instrument_ids, at)]:
        found.setdefault(statement.instrument_id, []).append(statement)
    if at is not None:
        today = at.astimezone(IST).date()
        found = {
            company: [s for s in statements if s.action.ex_date <= today]
            for company, statements in found.items()
        }
    return {company: company_actions(statements) for company, statements in found.items()}
