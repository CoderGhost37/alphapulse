import httpx2
from sqlalchemy.orm import Session

from alphapulse.clock import Clock, utc_now
from alphapulse.extraction import openai_client, runs
from alphapulse.jobs.job import JobContext
from alphapulse.settings import Settings


def extract_documents(context: JobContext) -> int:
    """Send each queued run once. Reads the key only when there is something to send."""
    with Session(context.engine) as session:
        if not runs.has_work(session):
            return 0
    try:
        key = openai_client.api_key(Settings())
    except openai_client.KeyMissingError as error:
        runs.fail_queued(context.engine, utc_now(), f"Not sent: {error}.")
        raise
    with openai_client.client(key) as http:
        return send_queued(context, http)


def send_queued(context: JobContext, http: httpx2.Client, clock: Clock = utc_now) -> int:
    return runs.process_queue(context.engine, http, clock)
