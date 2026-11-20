"""Fetches AMFI's public NAV files. Every request goes through a client from `amfi_client`, so
tests pass a mock transport and nothing here reaches the network on its own.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import format_datetime, parsedate_to_datetime

import httpx2

# www.amfiindia.com/spages/NAVAll.txt redirects here (spike, 16 Nov 2026). Redirects are still
# followed in case it moves again.
NAVALL_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"
HISTORY_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
USER_AGENT = "AlphaPulse/0.1 (private NAV reader)"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class AmfiResponseError(Exception):
    """AMFI answered with something other than one of its files."""


@dataclass(frozen=True)
class Validators:
    """What the last stored download said about itself, for a conditional request."""

    etag: str | None
    last_modified: datetime | None


@dataclass(frozen=True)
class Download:
    url: str
    content: bytes
    content_type: str
    etag: str | None
    last_modified: datetime | None


@dataclass(frozen=True)
class NotModified:
    etag: str | None
    last_modified: datetime | None


def amfi_client(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    return httpx2.Client(transport=transport, headers={"User-Agent": USER_AGENT}, timeout=60.0)


def amfi_date(day: date) -> str:
    """AMFI's `DD-Mon-YYYY`, with English month names whatever the locale."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def _last_modified(response: httpx2.Response) -> datetime | None:
    header = response.headers.get("Last-Modified")
    if not header:
        return None
    try:
        return parsedate_to_datetime(header).astimezone(UTC)
    except (TypeError, ValueError):
        return None


def _amfi_file(url: str, response: httpx2.Response) -> Download:
    content_type = response.headers.get("Content-Type", "")
    if response.status_code != 200:
        raise AmfiResponseError(f"{url} answered HTTP {response.status_code}")
    # The history download has sent the same text file as text/plain and as text/html within
    # minutes (21 Nov 2026), so the body decides, not the media type.
    if response.content.lstrip().startswith(b"<"):
        raise AmfiResponseError(f"{url} sent an HTML page instead of its text file")
    return Download(
        url=url,
        content=response.content,
        content_type=content_type or "text/plain",
        etag=response.headers.get("ETag"),
        last_modified=_last_modified(response),
    )


def fetch_navall(client: httpx2.Client, previous: Validators | None) -> Download | NotModified:
    headers = {}
    if previous and previous.etag:
        headers["If-None-Match"] = previous.etag
    if previous and previous.last_modified:
        headers["If-Modified-Since"] = format_datetime(
            previous.last_modified.astimezone(UTC), usegmt=True
        )
    response = client.get(NAVALL_URL, headers=headers, follow_redirects=True)
    if response.status_code == 304:
        return NotModified(response.headers.get("ETag"), _last_modified(response))
    return _amfi_file(NAVALL_URL, response)


def fetch_history(client: httpx2.Client, amc_id: int, from_date: date, to_date: date) -> Download:
    """One window of the history download. AMFI answers a window it will not serve with a 302 to
    an HTML page rather than an error, so any redirect is a failure here, never an empty result.
    """
    params = {"frmdt": amfi_date(from_date), "todt": amfi_date(to_date), "mf": str(amc_id)}
    url = str(httpx2.URL(HISTORY_URL, params=params))
    response = client.get(url, follow_redirects=False)
    if response.is_redirect:
        raise AmfiResponseError(
            f"AMFI redirected {url} to {response.headers.get('Location', 'an unknown page')}, "
            "which it does when a window is too long or the endpoint has moved"
        )
    return _amfi_file(url, response)
