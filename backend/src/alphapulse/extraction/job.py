import httpx2
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.clock import Clock, utc_now
from alphapulse.extraction import openai_client, runs
from alphapulse.jobs.job import JobContext
from alphapulse.settings import Settings


def extract_documents(context: JobContext) -> int:
    """Send each queued run once. Reads the key only when there is something to send."""
    with Session(_engine(context)) as session:
        if not runs.has_work(session):
            return 0
    try:
        key = openai_client.api_key(Settings())
    except openai_client.KeyMissingError as error:
        runs.fail_queued(_engine(context), utc_now(), f"Not sent: {error}.")
        raise
    with openai_client.client(key) as http:
        return send_queued(context, http)


def send_queued(context: JobContext, http: httpx2.Client, clock: Clock = utc_now) -> int:
    return runs.process_queue(_engine(context), http, clock)


def _engine(context: JobContext) -> Engine:
    # The runner pins the job's session to one connection, which holds the job's lock. Each run
    # step commits on its own connection from the same engine.
    bind = context.session.get_bind()
    return bind if isinstance(bind, Engine) else bind.engine
