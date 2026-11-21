# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Fetch one month's AMC portfolio files into the store, without a browser.

    uv run fetch_month.py --data ../../.data/mf-consensus --month 2026-11
    uv run fetch_month.py --data ../../.data/mf-consensus --month 2026-10 --check
    uv run fetch_month.py --data ../../.data/mf-consensus --verify

The store is raw/<amc_slug>/<month>/ under --data, with raw/<amc_slug>/manifest.json
recording each file's address, size and SHA-256. Every other script reads the store and
never the network, and a file already stored is never fetched again.

For a new month this reads only what each AMC's manifest already holds: the address of
its portfolio page, and last month's file addresses. A file is found either because its
address follows from the month, or because the portfolio page links to it and names the
month. An AMC it cannot reach this way is listed with its page, for one visit by hand.

--check fetches no file. For a month already stored it says which AMCs these two ways
would have reached, by comparing with the stored addresses.
"""

import argparse
import calendar
import datetime
import hashlib
import html
import json
import pathlib
import re
import subprocess
import sys
import urllib.parse
import zipfile

AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
# A quoted link, also when the page holds it inside escaped text (\\"...\\").
FILE_LINK = re.compile(r"""["']([^"'<>\\]+?\.(?:xlsx|xlsb|xls|zip)(?:\?[^"'<>\\]*)?)\\?["']""", re.IGNORECASE)
# Spreadsheets and zips start with one of these.
MAGIC = (b"PK", b"\xd0\xcf\x11\xe0")
SEPARATORS = {"dot": ".", "dash": "-", "under": "_", "space": " ", "encoded": "%20", "none": "", "slash": "/"}


def shift(month: str, by: int) -> str:
    year, index = divmod(int(month[:4]) * 12 + int(month[5:]) - 1 + by, 12)
    return f"{year}-{index + 1:02d}"


def month_end(month: str) -> datetime.date:
    year, number = int(month[:4]), int(month[5:])
    return datetime.date(year, number, calendar.monthrange(year, number)[1])


def renderings(month: str, role: str) -> dict[str, str]:
    """Every way a file address writes this month, mapped to a placeholder that names the form."""
    end = month_end(month)
    year, short, number, day = f"{end.year}", f"{end.year % 100:02d}", f"{end.month:02d}", f"{end.day:02d}"
    out: dict[str, str] = {}
    for sep_name, sep in SEPARATORS.items():
        for name_key, name in (("B", end.strftime("%B")), ("b", end.strftime("%b"))):
            for case_key, cased in (("", name), ("U", name.upper()), ("L", name.lower())):
                tag = f"{sep_name}.{name_key}{case_key}"
                out[f"{day}{sep}{cased}{sep}{year}"] = f"{{{role}.dmy.{tag}}}"
                out[f"{day}{sep}{cased}{sep}{short}"] = f"{{{role}.dmy2.{tag}}}"
                out[f"{cased}{sep}{year}"] = f"{{{role}.my.{tag}}}"
                out[f"{cased}{sep}{short}"] = f"{{{role}.my2.{tag}}}"
        out[f"{day}{sep}{number}{sep}{year}"] = f"{{{role}.num_dmy.{sep_name}}}"
        out[f"{day}{sep}{number}{sep}{short}"] = f"{{{role}.num_dmy2.{sep_name}}}"
        out[f"{year}{sep}{number}{sep}{day}"] = f"{{{role}.num_ymd.{sep_name}}}"
        out[f"{year}{sep}{number}"] = f"{{{role}.num_ym.{sep_name}}}"
        out[f"{number}{sep}{year}"] = f"{{{role}.num_my.{sep_name}}}"
    return out


def date_forms(month: str) -> dict[str, str]:
    """The as-of month and the month after it, when AMCs upload, as text to placeholder."""
    return renderings(shift(month, 1), "upload") | renderings(month, "asof")


def predict(address: str, known_month: str, wanted_month: str) -> str:
    """The address a file would have for `wanted_month` if only the dates in it change."""
    forms = date_forms(known_month)
    for text in sorted(forms, key=len, reverse=True):
        address = address.replace(text, forms[text])
    for text, placeholder in date_forms(wanted_month).items():
        address = address.replace(placeholder, text)
    return address


def names_month(address: str, month: str) -> bool:
    """Whether a link's own text states this as-of month, as "31 October 2026" or "31102026"."""
    end = month_end(month)
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", urllib.parse.unquote(address).lower()).split())
    year = f"(?:{end.year}|{end.year % 100:02d})"
    names = {end.strftime("%B").lower(), end.strftime("%b").lower()} | ({"sept"} if end.month == 9 else set())
    named = rf"(?<![a-z])(?:{'|'.join(sorted(names, key=len, reverse=True))}) ?(?:\d{{1,2}}(?:st|nd|rd|th)? )?{year}(?!\d)"
    numbered = rf"(?<!\d)(?:2[89]|3[01]) ?{end.month:02d} ?{year}(?!\d)|(?<!\d){end.year} ?{end.month:02d} ?(?:2[89]|3[01])(?!\d)"
    return bool(re.search(f"{named}|{numbered}", text))


def get(address: str) -> bytes:
    done = subprocess.run(["curl", "-sL", "--max-time", "60", "-A", AGENT, address], capture_output=True, check=False)
    return done.stdout


def page_links(page_address: str) -> set[str]:
    """Every spreadsheet and zip link on the AMC's page."""
    text = html.unescape(get(page_address).decode("utf-8", "replace")).replace("\\/", "/")
    return {urllib.parse.urljoin(page_address, found.strip()) for found in FILE_LINK.findall(text)}


def file_name(address: str) -> str:
    return urllib.parse.unquote(urllib.parse.urlsplit(address).path.rsplit("/", 1)[-1])


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def candidates(manifest: dict, month: str) -> set[str]:
    stored = [f for f in manifest["files"] if str(f.get("url", "")).startswith("http")]
    earlier = sorted({f["month"] for f in stored if f["month"] < month})
    found: set[str] = set()
    if earlier:
        found |= {predict(f["url"], earlier[-1], month) for f in stored if f["month"] == earlier[-1]}
    for page in re.findall(r"https?://[^\s,;()]+", manifest.get("listing_url") or "")[:2]:
        found |= page_links(page)
    # An address that does not state the month could be last month's file under a new query string.
    return {address for address in found if names_month(address, month) and not names_month(address, shift(month, -1))}


def store(data: pathlib.Path, manifest: dict, month: str, address: str) -> bool:
    """Download one file into the store and record it. False when the address has no spreadsheet."""
    body = get(address)
    if not body.startswith(MAGIC):
        return False
    if hashlib.sha256(body).hexdigest() in {f.get("sha256") for f in manifest["files"]}:
        # The same bytes as a stored file: an earlier month served again.
        return False
    folder = data / "raw" / manifest["slug"] / month
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / file_name(address)
    path.write_bytes(body)
    manifest["files"].append({"month": month, "path": f"{month}/{path.name}", "url": address, "sha256": sha256(path), "bytes": len(body)})
    if zipfile.is_zipfile(path) and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            for member in archive.namelist():
                inner = folder / pathlib.PurePosixPath(member).name
                if member.endswith("/") or not inner.name:
                    continue
                inner.write_bytes(archive.read(member))
                manifest["files"].append({"month": month, "path": f"{month}/{inner.name}", "url": f"extracted from {month}/{path.name}", "sha256": sha256(inner), "bytes": inner.stat().st_size})
    return True


def verify(data: pathlib.Path, manifests: list[tuple[pathlib.Path, dict]]) -> int:
    files = wrong = 0
    for path, manifest in manifests:
        for entry in manifest["files"]:
            files += 1
            stored = path.parent / entry["path"]
            if not stored.exists() or (entry.get("sha256") and sha256(stored) != entry["sha256"]):
                wrong += 1
                print(f"  {manifest['slug']}: {entry['path']} is missing or differs from its manifest")
    print(f"store: {files} files recorded in {len(manifests)} manifests, {wrong} missing or changed")
    return 1 if wrong else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=pathlib.Path, required=True)
    parser.add_argument("--month")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--only", help="one AMC slug")
    args = parser.parse_args()

    manifests = [(path, json.loads(path.read_text())) for path in sorted((args.data / "raw").glob("*/manifest.json"))]
    if args.only:
        manifests = [(path, manifest) for path, manifest in manifests if manifest["slug"] == args.only]
    if args.verify:
        return verify(args.data, manifests)
    if not args.month:
        parser.error("--month is required unless --verify is given")

    reached, visit = [], []
    for path, manifest in manifests:
        slug = manifest["slug"]
        have = {f["url"] for f in manifest["files"] if f["month"] == args.month and str(f.get("url", "")).startswith("http")}
        last_count = sum(1 for f in manifest["files"] if f["month"] == shift(args.month, -1) and str(f.get("url", "")).startswith("http"))
        page = manifest.get("listing_url") or "no page on file"
        if args.check:
            if not have:
                continue
            found = {file_name(address) for address in candidates(manifest, args.month)}
            hit = sum(1 for address in have if file_name(address) in found)
            (reached if hit == len(have) else visit).append(f"{slug} ({hit} of {len(have)} files)")
            continue
        if have:
            reached.append(f"{slug} (stored, {len(have)} files)")
            continue
        fetched = sum(1 for address in sorted(candidates(manifest, args.month)) if store(args.data, manifest, args.month, address))
        if fetched:
            path.write_text(json.dumps(manifest, indent=2) + "\n")
        if fetched and fetched >= last_count:
            reached.append(f"{slug} ({fetched} files)")
        else:
            visit.append(f"{slug} ({fetched} files, {last_count} last month): {page}")
    verb = "would be reached" if args.check else "in the store"
    print(f"{args.month}: {len(reached)} AMCs {verb}, {len(visit)} need a visit")
    for line in reached:
        print(f"  ok     {line}")
    for line in visit:
        print(f"  visit  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
