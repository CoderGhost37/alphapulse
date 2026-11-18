"""The two OpenAI calls the extractor makes. Tests pass a mock transport, so nothing here reaches
the network on its own.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2

from alphapulse.settings import Settings

RESPONSES_URL = "https://api.openai.com/v1/responses"
COUNT_URL = "https://api.openai.com/v1/responses/input_tokens"
# A 50-page chapter took 33 s in the pilot. Low-effort reasoning over a long report can take a
# few minutes, and a timed-out request may still be billed.
GENERATION_TIMEOUT = httpx2.Timeout(600, connect=15)
COUNT_TIMEOUT = httpx2.Timeout(60, connect=15)


class KeyMissingError(Exception):
    """The worker has no OpenAI key file to read."""


class OpenAIError(Exception):
    """OpenAI answered with something other than the JSON this call expects."""


@dataclass(frozen=True)
class Reply:
    """A generation answer as received: the HTTP status and the body text exactly."""

    status: int
    text: str

    def json(self) -> object:
        try:
            parsed: object = json.loads(self.text)
        except ValueError:
            return None
        return parsed


def api_key(settings: Settings) -> str:
    path: Path | None = settings.openai_api_key_file
    if path is None:
        raise KeyMissingError("OPENAI_API_KEY_FILE is not set, so nothing can be sent to OpenAI")
    try:
        key = path.read_text().strip()
    except OSError as error:
        raise KeyMissingError(f"the OpenAI key file cannot be read ({error.strerror})") from None
    if not key:
        raise KeyMissingError("the OpenAI key file is empty")
    return key


def client(key: str, transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    return httpx2.Client(
        transport=transport,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        follow_redirects=False,
    )


def count_input_tokens(http: httpx2.Client, body: dict[str, Any]) -> int:
    """How many input tokens the request would use. OpenAI does not bill this call."""
    response = http.post(COUNT_URL, content=json.dumps(body), timeout=COUNT_TIMEOUT)
    if response.status_code != 200:
        raise OpenAIError(f"the token count answered HTTP {response.status_code}")
    try:
        counted = response.json()["input_tokens"]
    except (ValueError, KeyError, TypeError):
        raise OpenAIError("the token count answer has no input_tokens") from None
    if type(counted) is not int or counted <= 0:
        raise OpenAIError("the token count answer is not a positive whole number")
    return counted


def generate(http: httpx2.Client, body: dict[str, Any]) -> Reply:
    """Run the request once. Raises httpx2.TransportError when no answer arrived, in which case
    OpenAI may still have billed it.
    """
    response = http.post(RESPONSES_URL, content=json.dumps(body), timeout=GENERATION_TIMEOUT)
    return Reply(response.status_code, response.text)
