"""FIIs' and DIIs' daily buying and selling in the cash market, from Upstox, with every revision.

The job runs at 19:00 IST and again at 08:00, which catches a figure Upstox had not posted by
the evening. A run asks Upstox only for a participant that lacks the latest completed session,
so a run on a weekend or after the figure is stored sends nothing. It reads the latest 30
sessions, then 30 at a time before them, until a window reaches a stored day or the start of
Upstox's history, so the first run backfills from 1 Apr 2026 and a run after a long gap fills it.

Each window's figures are compared with the stored ones: a new or changed figure adds a row known
from the run's start, an unchanged one adds nothing. A figure Upstox revises after the next
session's run is not seen, since each run reads back only to what it has stored.
"""

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import MarketFlow
from alphapulse.models.enums import FlowParticipant, Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox.bars import latest_completed_session
from alphapulse.upstox.client import UpstoxClient, open_client
from alphapulse.upstox.errors import UpstoxResponseError

log = logging.getLogger(__name__)

ARTIFACT_TYPE = "application/json"
HISTORY_START = date(2026, 4, 1)
# Seven months of 30-session windows reach the start; a long gap needs a few more.
MAX_WINDOWS = 24

type Figures = dict[tuple[str, date], tuple[Decimal, Decimal]]


def current_figures(session: Session, participant: FlowParticipant) -> Figures:
    """Each stored day's latest buy and sell by segment."""
    rows = session.execute(
        select(MarketFlow.segment, MarketFlow.day, MarketFlow.buy, MarketFlow.sell)
        .where(MarketFlow.participant == participant)
        .order_by(MarketFlow.segment, MarketFlow.day, MarketFlow.known_from.desc())
        .ext(distinct_on(MarketFlow.segment, MarketFlow.day))
    )
    return {(segment, day): (buy, sell) for segment, day, buy, sell in rows}


def _newest(held: Figures) -> date | None:
    return max((day for _, day in held), default=None)


def _refresh(
    session: Session,
    client: UpstoxClient,
    store: RawStore,
    participant: FlowParticipant,
    held: Figures,
    now: datetime,
) -> int:
    """Reads windows back from the latest until one reaches a day in `held`, and stores each
    new or changed figure, adding it to `held`.
    """
    newest = _newest(held)
    written = 0
    through: date | None = None
    for _ in range(MAX_WINDOWS):
        response = client.market_flows(participant, through)
        artifact = store.put(
            session,
            source=Source.UPSTOX,
            name=f"GET {response.path}",
            content=response.body,
            content_type=ARTIFACT_TYPE,
            fetched_at=now,
        )
        if through is not None and response.rows and response.rows[-1].day > through:
            raise UpstoxResponseError(f"GET {response.path} sent days after {through}")
        for row in response.rows:
            if held.get((row.segment, row.day)) == (row.buy, row.sell):
                continue
            session.add(
                MarketFlow(
                    day=row.day,
                    participant=participant,
                    segment=row.segment,
                    known_from=now,
                    buy=row.buy,
                    sell=row.sell,
                    net=row.net,
                    raw_artifact_id=artifact.id,
                )
            )
            held[row.segment, row.day] = row.buy, row.sell
            written += 1
        if not response.rows:
            break
        oldest = response.rows[0].day
        if (newest is not None and oldest <= newest) or oldest <= HISTORY_START:
            break
        through = oldest - timedelta(days=1)
    session.flush()
    return written


def store_flows(context: JobContext, client: UpstoxClient, store: RawStore) -> int:
    session, now = context.session, context.started_at
    latest = latest_completed_session(load_calendar(session), now)
    written = 0
    through: dict[str, date | None] = {}
    for participant in FlowParticipant:
        held = current_figures(session, participant)
        newest = _newest(held)
        if newest is None or newest < latest:
            written += _refresh(session, client, store, participant, held, now)
        through[f"{participant}_through"] = _newest(held)
    log.info(
        "FII and DII flows stored",
        extra={
            "latest_session": latest,
            **through,
            "requests": client.requests_sent,
            "rows": written,
        },
    )
    return written


def fii_dii(context: JobContext) -> int:
    settings = Settings()
    with open_client(settings) as client:
        return store_flows(context, client, RawStore(settings.raw_data_dir))
