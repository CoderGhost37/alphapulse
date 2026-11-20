"""The `amfi_nav` job: fetch NAVAll.txt if it changed, keep the raw file, upsert schemes and NAVs,
record the fetch with its checks in `amfi_nav_fetch`, and store each scheme's tax class.
"""

from datetime import date

import httpx2
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alphapulse.amfi import checks
from alphapulse.amfi.http import Download, Validators, amfi_client, fetch_navall
from alphapulse.amfi.parse import NAVALL, HeaderMismatchError, parse
from alphapulse.amfi.store import Authority, WriteResult, write_rows
from alphapulse.clock import IST
from alphapulse.jobs.job import JobContext
from alphapulse.market_calendar_store import load_calendar
from alphapulse.models import AmfiNavFetch, NavSnapshot, Scheme
from alphapulse.models.enums import Source
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.tax.schemes import classify_schemes

ACTOR = "amfi_nav"


def latest_nav_dates(session: Session) -> list[date | None]:
    """Each scheme's latest NAV date, one primary-key probe per scheme, None for no NAV."""
    latest = (
        select(func.max(NavSnapshot.nav_date))
        .where(NavSnapshot.scheme_id == Scheme.id)
        .scalar_subquery()
    )
    return list(session.scalars(select(latest)))


def _last_fetch(session: Session, *, with_file: bool) -> AmfiNavFetch | None:
    statement = select(AmfiNavFetch).order_by(AmfiNavFetch.id.desc()).limit(1)
    if with_file:
        statement = statement.where(AmfiNavFetch.http_status == 200)
    return session.scalars(statement).one_or_none()


def ingest_navall(context: JobContext, client: httpx2.Client, store: RawStore) -> int:
    session = context.session
    now = context.started_at
    previous = _last_fetch(session, with_file=False)
    previous_file = _last_fetch(session, with_file=True)
    fetched = fetch_navall(
        client,
        Validators(previous_file.etag, previous_file.last_modified) if previous_file else None,
    )

    fetch = AmfiNavFetch(
        job_run_id=context.run_id,
        fetched_at=now,
        http_status=304,
        etag=fetched.etag,
        last_modified=fetched.last_modified,
        problems={},
    )
    written: WriteResult | None = None
    if isinstance(fetched, Download):
        artifact = store.put(
            session,
            source=Source.AMFI,
            name=fetched.url,
            content=fetched.content,
            content_type=fetched.content_type,
            fetched_at=now,
        )
        try:
            parsed = parse(fetched.content, NAVALL)
        except HeaderMismatchError as error:
            raise ValueError(f"{error} The file is at {store.path(artifact.sha256)}.") from error
        written = write_rows(
            session,
            parsed.rows,
            artifact_id=artifact.id,
            authority=Authority.LATEST,
            actor=ACTOR,
            at=now,
        )
        fetch.http_status = 200
        fetch.raw_artifact_id = artifact.id
        fetch.data_rows = len(parsed.rows)
        fetch.problems = parsed.problem_counts()
        fetch.newest_nav_date = max((row.nav_date for row in parsed.rows), default=None)
    elif previous_file:
        # A 304 may leave the validators out; they still describe the file AMFI is serving.
        fetch.etag = fetch.etag or previous_file.etag
        fetch.last_modified = fetch.last_modified or previous_file.last_modified

    calendar = load_calendar(session)
    expected = checks.expected_nav_date(now, calendar)
    business = checks.business_date(now, calendar)
    latest = latest_nav_dates(session)
    results = [
        checks.row_count(fetch.data_rows, previous_file.data_rows if previous_file else None),
        checks.nav_moves(written.moves if written else None),
        checks.freshness(
            latest, expected, calendar.years_missing_holidays(now.astimezone(IST).date())
        ),
        checks.dormant(latest, expected, previous.dormant_schemes if previous else None),
    ]
    fetch.business_date = business
    fetch.schemes_at_business_date = sum(1 for day in latest if day and day >= business)
    fetch.dormant_schemes = checks.dormant_count(latest, expected)
    fetch.checks = {result.name: result.model_dump(mode="json") for result in results}
    session.add(fetch)
    # Every run, so schemes stored before tax classes existed are classified without a new file.
    classified = classify_schemes(session, now=now)
    return (written.rows_changed if written else 0) + classified


def amfi_nav(context: JobContext) -> int:
    settings = Settings()
    with amfi_client() as client:
        return ingest_navall(context, client, RawStore(settings.raw_data_dir))
