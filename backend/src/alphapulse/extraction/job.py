"""The worker job that sends queued extraction runs to OpenAI."""

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from alphapulse.clock import utc_now
from alphapulse.extraction import openai_client, runs
from alphapulse.jobs.job import JobContext
from alphapulse.settings import Settings


def extract_documents(context: JobContext) -> int:
    """Send each queued run once. Reads the key only when there is something to send."""
    engine = context.session.get_bind()
    if not isinstance(engine, Engine):
        raise TypeError("the job session must be bound to an engine")
    with Session(engine) as session:
        if not runs.has_work(session):
            return 0
    key = openai_client.api_key(Settings())
    with openai_client.client(key) as http:
        return runs.process_queue(engine, http, utc_now)
