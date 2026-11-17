#!/usr/bin/env python3
"""Throwaway probe for the research funnel's Phase R0 source spike.

Stdlib only. Fetches each source once, saves the raw body under --out
(default ./raw) and prints status, content type and size.

    python3 spikes/research-sources/probe.py            # every source
    python3 spikes/research-sources/probe.py imf mospi  # some sources
"""

import argparse
import pathlib
import urllib.error
import urllib.request

# The IMF's CDN refuses browser-like agents that do not look like a real
# browser, but accepts a plain curl-style one.
UA = "curl/8.5.0"

SOURCES = {
    "worldbank": [
        (
            "wb-india-gdp.json",
            "https://api.worldbank.org/v2/country/IND/indicator/NY.GDP.MKTP.KD.ZG"
            "?format=json&mrv=5",
        ),
    ],
    "pinksheet": [
        (
            "cmo-monthly.xlsx",
            "https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e"
            "-0050012026/related/CMO-Historical-Data-Monthly.xlsx",
        ),
    ],
    "imf": [
        ("imf-gdp.json", "https://www.imf.org/external/datamapper/api/v1/NGDP_RPCH/IND"),
        ("imf-weo-dataflow.json", "https://api.imf.org/external/sdmx/3.0/structure/dataflow/IMF.RES/WEO/+"),
    ],
    "mospi": [
        ("mospi-iip-monthly.json", "https://api.mospi.gov.in/api/iip/getIIPMonthly"),
        ("mospi-iip-annual.json", "https://api.mospi.gov.in/api/iip/getIIPAnnual"),
        ("mospi-cpi-index.json", "https://api.mospi.gov.in/api/cpi/getCPIIndex"),
    ],
    "rbi": [
        ("rbi-press-releases.xml", "https://rbi.org.in/pressreleases_rss.xml"),
    ],
    "nifty": [
        ("nifty500.csv", "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"),
    ],
    "nsdl": [
        (
            "nsdl-fpi-sector-index.html",
            "https://www.fpi.nsdl.co.in/web/Reports/FPI_Fortnightly_Selection.aspx",
        ),
    ],
}


def fetch(url: str, path: pathlib.Path) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
            path.write_bytes(body)
            return f"{resp.status} {resp.headers.get('Content-Type')} {len(body)}B"
    except urllib.error.HTTPError as e:
        return f"{e.code} {e.headers.get('Content-Type')}"
    except (urllib.error.URLError, TimeoutError) as e:
        return f"failed: {e}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sources", nargs="*", choices=[[], *SOURCES], default=[])
    parser.add_argument("--out", default="raw", type=pathlib.Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for name in args.sources or SOURCES:
        for filename, url in SOURCES[name]:
            print(f"{name:10} {filename:28} {fetch(url, args.out / filename)}")


if __name__ == "__main__":
    main()
