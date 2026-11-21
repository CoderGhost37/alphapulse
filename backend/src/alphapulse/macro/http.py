"""Fetches official macro series. Every request goes through a client from `macro_client`, so
tests pass a mock transport and nothing here reaches the network on its own.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import httpx2

WORLD_BANK_URL = "https://api.worldbank.org/v2/country/{country}/indicator/{indicator}"
# IMF Data API (SDMX 3.0). `+` asks for the latest stable version of the WEO dataflow, and the
# key is COUNTRY.INDICATOR.FREQUENCY with `+` joining values. DataMapper's API, the old route,
# answered 404 "Blob not found" to every path on 21 Nov 2026.
IMF_URL = "https://api.imf.org/external/sdmx/3.0/data/dataflow/IMF.RES/WEO/+/{key}"
MOSPI_IIP_URL = "https://api.mospi.gov.in/api/iip/getIIPMonthly"
MOSPI_CPI_URL = "https://api.mospi.gov.in/api/cpi/getCPIData"
MOSPI_WPI_URL = "https://api.mospi.gov.in/api/wpi/getWpiRecords"
MOSPI_NAS_URL = "https://api.mospi.gov.in/api/nas/getNASData"
FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
# FRED's own monthly averages, which it gives only for finished months.
FRED_FIRST_MONTH = "2000-01-01"
# imf.org's CDN refused an agent that named no known HTTP client (spike, 17 Nov 2026).
USER_AGENT = "AlphaPulse/0.1 python-httpx"
# The largest page MOSPI serves; it rejects a bigger `limit`.
MOSPI_PAGE_SIZE = 200
# The CPI route's own cap is lower; it refuses a `limit` above 100.
MOSPI_CPI_PAGE_SIZE = 100


class MacroResponseError(Exception):
    """A source answered with something other than its JSON data."""


class MacroRateLimitedError(MacroResponseError):
    """A source refused the request for coming too often. A later run can simply try again."""


@dataclass(frozen=True)
class Download:
    url: str
    content: bytes
    content_type: str


def macro_client(transport: httpx2.BaseTransport | None = None) -> httpx2.Client:
    return httpx2.Client(
        transport=transport,
        headers={"User-Agent": USER_AGENT},
        timeout=60.0,
        follow_redirects=True,
    )


def _json(client: httpx2.Client, url: str) -> Download:
    return _checked(url, client.get(url))


def _checked(url: str, response: httpx2.Response) -> Download:
    content_type = response.headers.get("Content-Type", "")
    if response.status_code == 429:
        wait = response.headers.get("Retry-After")
        after = f", retry after {wait} s" if wait else ""
        raise MacroRateLimitedError(
            f"{url} answered HTTP 429 (rate limited{after}); nothing was stored and a later run "
            "can retry"
        )
    if response.status_code != 200:
        raise MacroResponseError(f"{url} answered HTTP {response.status_code}")
    if "json" not in content_type.lower():
        raise MacroResponseError(f"{url} sent {content_type or 'no content type'}, not JSON")
    return Download(url=url, content=response.content, content_type=content_type)


def fetch_world_bank(client: httpx2.Client, indicator: str, country: str) -> Download:
    """One country per request: the API stalls on a multi-country query (spike, 17 Nov 2026)."""
    base = WORLD_BANK_URL.format(country=country, indicator=indicator)
    return _json(client, str(httpx2.URL(base, params={"format": "json", "per_page": "20000"})))


def fetch_imf(
    client: httpx2.Client, countries: Sequence[str], indicators: Sequence[str]
) -> Download:
    """Every annual series for these countries and indicators in one request, the only one a
    run makes: IMF's terms forbid bulk automated download.
    """
    key = f"{'+'.join(countries)}.{'+'.join(indicators)}.A"
    url = str(httpx2.URL(IMF_URL.format(key=key), params={"dimensionAtObservation": "TIME_PERIOD"}))
    # Without the Accept header the API answers SDMX-ML.
    return _checked(url, client.get(url, headers={"Accept": "application/json"}))


def fetch_mospi_iip(client: httpx2.Client, base_year: str, year: int, page: int) -> Download:
    params = {
        "base_year": base_year,
        "year": str(year),
        "page": str(page),
        "limit": str(MOSPI_PAGE_SIZE),
    }
    return _json(client, str(httpx2.URL(MOSPI_IIP_URL, params=params)))


def fetch_mospi_cpi(client: httpx2.Client, filters: Mapping[str, str], page: int) -> Download:
    params = {**filters, "page": str(page), "limit": str(MOSPI_CPI_PAGE_SIZE)}
    return _json(client, str(httpx2.URL(MOSPI_CPI_URL, params=params)))


def fetch_mospi_wpi(client: httpx2.Client, filters: Mapping[str, str], page: int) -> Download:
    params = {**filters, "page": str(page), "limit": str(MOSPI_PAGE_SIZE)}
    return _json(client, str(httpx2.URL(MOSPI_WPI_URL, params=params)))


def fetch_mospi_nas(client: httpx2.Client, filters: Mapping[str, str], page: int) -> Download:
    params = {**filters, "page": str(page), "limit": str(MOSPI_PAGE_SIZE)}
    return _json(client, str(httpx2.URL(MOSPI_NAS_URL, params=params)))


def fetch_fred(client: httpx2.Client, series_id: str, api_key: str) -> Download:
    """Monthly averages for one series. The key goes on the request only: the URL kept as the
    artifact name, and any error, leave it out.
    """
    params = {
        "series_id": series_id,
        "file_type": "json",
        "frequency": "m",
        "aggregation_method": "avg",
        "observation_start": FRED_FIRST_MONTH,
    }
    shown = str(httpx2.URL(FRED_URL, params=params))
    response = client.get(FRED_URL, params={**params, "api_key": api_key})
    if response.status_code != 200:
        try:
            reason = response.json().get("error_message", "")
        except ValueError:
            reason = ""
        raise MacroResponseError(f"{shown} answered HTTP {response.status_code} {reason}".strip())
    return _checked(shown, response)
