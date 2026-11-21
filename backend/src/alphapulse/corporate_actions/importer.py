"""Load an NSE corporate actions file Kushagra uploaded: keep it in the raw store, store each
bonus and split it states for an instrument AlphaPulse keeps, and record what it held.

A line's symbol is joined to an ISIN through the instruments table: an instrument's own NSE
symbol first, then Upstox's NSE equity catalogue for a symbol no instrument carries. An action
Upstox already lists with the same ex-date and factor is not stored again, nor is one an earlier
file stored. One that disagrees with Upstox or with an earlier file is stored, and the dispute is
shown wherever the action is read, never resolved. Every line naming a bonus or split that
cannot be read or matched is kept with its reason. The file loads in one transaction.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.companies.eps_basis import ShareAction
from alphapulse.corporate_actions import share_actions
from alphapulse.corporate_actions.nse_file import FileLine, parse_nse_file
from alphapulse.corporate_actions.share_actions import Dispute
from alphapulse.models import ActionFile, FiledAction, Instrument, UpstoxInstrument
from alphapulse.models.enums import Source, UpstoxSegment
from alphapulse.raw_store import RawStore

# NSE's download for a few years of every equity is a few MB.
MAX_FILE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Imported:
    file: ActionFile
    # Disputes of the instruments the file names, after it loaded.
    disputes: tuple[Dispute, ...]


def _instruments(session: Session, symbols: Collection[str]) -> Mapping[str, int | str]:
    """Each symbol's instrument id, or why it has none."""
    own: dict[str, list[int]] = {}
    for instrument in session.scalars(select(Instrument).where(Instrument.symbol.in_(symbols))):
        own.setdefault(instrument.symbol or "", []).append(instrument.id)
    listed = {
        symbol: instrument_id
        for symbol, instrument_id in session.execute(
            select(UpstoxInstrument.trading_symbol, Instrument.id)
            .join(Instrument, Instrument.isin == UpstoxInstrument.isin)
            .where(
                UpstoxInstrument.segment == UpstoxSegment.NSE_EQ,
                UpstoxInstrument.trading_symbol.in_(set(symbols) - set(own)),
            )
        )
    }
    found: dict[str, int | str] = {}
    for symbol in symbols:
        ids = own.get(symbol, [])
        if len(ids) > 1:
            found[symbol] = f"the symbol {symbol} names {len(ids)} instruments"
        elif ids:
            found[symbol] = ids[0]
        elif symbol in listed:
            found[symbol] = listed[symbol]
        else:
            found[symbol] = (
                f"no instrument AlphaPulse keeps has the NSE symbol {symbol}; a renamed company "
                "is listed under its old symbol"
            )
    return found


def _problem(line: FileLine, reason: str) -> dict[str, object]:
    return {
        "line": line.line,
        "symbol": line.symbol,
        "purpose": line.purpose,
        "ex_date": line.ex_date_text,
        "reason": reason,
    }


def import_nse_file(
    session: Session, store: RawStore, *, file_name: str, content: bytes, now: datetime
) -> Imported:
    """Load the file in the caller's transaction. Raises `NseFileError` when the file as a
    whole cannot be read, before anything is stored.
    """
    parsed = parse_nse_file(content)
    artifact = store.put(
        session,
        source=Source.NSE_FILE,
        name=file_name,
        content=content,
        content_type="text/csv",
        fetched_at=now,
    )
    matched = _instruments(session, {line.symbol for line in parsed.share_lines if line.symbol})
    ids = {found for found in matched.values() if isinstance(found, int)}
    upstox = {
        (s.instrument_id, s.action.kind, s.action.ex_date, s.action.factor)
        for statements in share_actions.read(session, ids).values()
        for s in statements.statements
        if s.source is Source.UPSTOX
    }
    stored = {
        (row.instrument_id, row.kind, row.ex_date, row.ratio_from, row.ratio_to)
        for row in session.scalars(select(FiledAction).where(FiledAction.instrument_id.in_(ids)))
    }
    upload = ActionFile(
        file_name=file_name,
        uploaded_at=now,
        raw_artifact_id=artifact.id,
        lines=parsed.lines,
        added=0,
        already_stored=0,
        listed_by_upstox=0,
        dividends=parsed.dividends,
        other=parsed.other,
        problems=[],
    )
    session.add(upload)
    session.flush()
    problems = []
    for line in parsed.share_lines:
        if line.problem is not None or line.ex_date is None:
            problems.append(_problem(line, line.problem or "the line has no ex-date"))
            continue
        instrument = matched[line.symbol]
        if isinstance(instrument, str):
            problems.append(_problem(line, instrument))
            continue
        for action in line.actions:
            factor = ShareAction(
                action.kind, line.ex_date, action.ratio_from, action.ratio_to
            ).factor
            key = (instrument, action.kind, line.ex_date, action.ratio_from, action.ratio_to)
            if (instrument, action.kind, line.ex_date, factor) in upstox:
                upload.listed_by_upstox += 1
            elif key in stored:
                upload.already_stored += 1
            else:
                stored.add(key)
                upload.added += 1
                session.add(
                    FiledAction(
                        instrument_id=instrument,
                        kind=action.kind,
                        ex_date=line.ex_date,
                        ratio_from=action.ratio_from,
                        ratio_to=action.ratio_to,
                        record_date=line.record_date,
                        purpose=line.purpose,
                        action_file_id=upload.id,
                        line=line.line,
                    )
                )
    upload.problems = problems
    session.flush()
    disputes = tuple(
        dispute
        for company in share_actions.read(session, ids).values()
        for dispute in company.disputes
    )
    return Imported(upload, disputes)
