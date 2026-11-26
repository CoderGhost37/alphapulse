# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Fetch one month's AMC portfolio files into the store, without a browser.

    uv run fetch_month.py --data ../../.data/mf-consensus --month 2026-11
    uv run fetch_month.py --data ../../.data/mf-consensus --month 2026-10 --check
    uv run fetch_month.py --data ../../.data/mf-consensus --record
    uv run fetch_month.py --data ../../.data/mf-consensus --verify

The store is raw/<amc_slug>/<month>/ under --data, with raw/<amc_slug>/manifest.json
recording each file's address, size and SHA-256. Every other script reads the store and
never the network, and a file already stored is never fetched again or overwritten.

A month's file is fetched only as the successor of a stored file: same name once dates,
counters and ids are taken out, and an address that states the new month. The files a
month needs are those of the newest month stored before it, and those of every month
stored after it, so history is fetched backward and a file one month could not get is
still followed from a later month that has it. Each follows the nearest earlier month that
has it, else the nearest later one. A new month has no later month, so it needs exactly
the previous month's files, and a scheme the AMC closed is not wanted again. Its address
is found either because it follows from the month, or because the AMC's portfolio page
links to it.
An AMC with a file that has no successor is listed with its page, for one visit by hand.
A scheme launched this month has no file to succeed, so it shows as Missing on the
workbook's Coverage tab until it is saved by hand.

--check fetches no file. For a month already stored it says which AMCs would have been
reached, by comparing the addresses found with the stored ones.
--record adds files saved by hand to their AMC's manifest. --verify fails when a stored
file is missing, changed, or in no manifest.
"""

import argparse
import calendar
import datetime
import hashlib
import html
import io
import json
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
import zipfile
from collections import Counter, defaultdict

AGENT = "AlphaPulse/0.1 (private portfolio reader)"
MAC_ONLY = {
    "bajaj-finserv", "edelweiss", "groww", "kotak-mahindra", "lic", "navi", "whiteoak-capital",
}
SUFFIXES = (".xlsx", ".xlsb", ".xls", ".zip")
# A quoted link, also when the page holds it inside escaped text (\\"...\\").
FILE_LINK = re.compile(r"""["']([^"'<>\\]+?\.(?:xlsx|xlsb|xls|zip)(?:\?[^"'<>\\]*)?)\\?["']""", re.IGNORECASE)
SEPARATORS = {"dot": ".", "dash": "-", "under": "_", "space": " ", "encoded": "%20", "none": "", "slash": "/"}
MONTH_WORDS = {name.lower() for name in (*calendar.month_name[1:], *calendar.month_abbr[1:], "sept")}
MONTH_FOLDER = re.compile(r"\d{4}-\d{2}")
# Seconds between downloads, so a run is a slow visitor.
PAUSE = 1.0


def shift(month: str, by: int) -> str:
    year, index = divmod(int(month[:4]) * 12 + int(month[5:]) - 1 + by, 12)
    return f"{year}-{index + 1:02d}"


def month_end(month: str) -> datetime.date:
    year, number = int(month[:4]), int(month[5:])
    return datetime.date(year, number, calendar.monthrange(year, number)[1])


def renderings(month: str, role: str) -> dict[str, str]:
    """Every way a file address writes this month, as a placeholder that names the form, to its text.

    Keyed by placeholder, because two forms can write the same text: May is both %B and %b.
    """
    end = month_end(month)
    year, short, number, day = f"{end.year}", f"{end.year % 100:02d}", f"{end.month:02d}", f"{end.day:02d}"
    out: dict[str, str] = {}
    for sep_name, sep in SEPARATORS.items():
        for name_key, name in (("B", end.strftime("%B")), ("b", end.strftime("%b"))):
            for case_key, cased in (("", name), ("U", name.upper()), ("L", name.lower())):
                tag = f"{sep_name}.{name_key}{case_key}"
                out[f"{{{role}.dmy.{tag}}}"] = f"{day}{sep}{cased}{sep}{year}"
                out[f"{{{role}.dmy2.{tag}}}"] = f"{day}{sep}{cased}{sep}{short}"
                out[f"{{{role}.my.{tag}}}"] = f"{cased}{sep}{year}"
                out[f"{{{role}.my2.{tag}}}"] = f"{cased}{sep}{short}"
                out[f"{{{role}.ym.{tag}}}"] = f"{year}{sep}{cased}"
        out[f"{{{role}.num_dmy.{sep_name}}}"] = f"{day}{sep}{number}{sep}{year}"
        out[f"{{{role}.num_dmy2.{sep_name}}}"] = f"{day}{sep}{number}{sep}{short}"
        out[f"{{{role}.num_ymd.{sep_name}}}"] = f"{year}{sep}{number}{sep}{day}"
        out[f"{{{role}.num_ym.{sep_name}}}"] = f"{year}{sep}{number}"
        out[f"{{{role}.num_my.{sep_name}}}"] = f"{number}{sep}{year}"
    return out


def date_forms(month: str) -> dict[str, str]:
    """The as-of month and the month after it, when AMCs upload, as placeholder to text."""
    return renderings(shift(month, 1), "upload") | renderings(month, "asof")


def predict(address: str, known_month: str, wanted_month: str) -> str:
    """The address a file would have for `wanted_month` if only the dates in it change."""
    forms = {text: placeholder for placeholder, text in date_forms(known_month).items()}
    for text in sorted(forms, key=len, reverse=True):
        address = address.replace(text, forms[text])
    for placeholder, text in date_forms(wanted_month).items():
        address = address.replace(placeholder, text)
    return address


def page_for(page: str, known_month: str, wanted_month: str) -> str:
    """The AMC's page address for another month, also when it takes the month alone, as month=October."""
    page = predict(page, known_month, wanted_month)
    words: dict[str, str] = {}
    for by in (0, 1):
        old, new = month_end(shift(known_month, by)), month_end(shift(wanted_month, by))
        for form in ("%B", "%b"):
            words.setdefault(old.strftime(form).lower(), new.strftime(form))

    def swap(match: re.Match[str]) -> str:
        found, word = match.group(1), words[match.group(1).lower()]
        return word.upper() if found.isupper() else word.lower() if found.islower() else word

    # One pass, so a month just written is not taken for the next one.
    return re.sub(rf"(?<==)({'|'.join(sorted(words, key=len, reverse=True))})(?=&|$)", swap, page, flags=re.IGNORECASE)


def names_month(address: str, month: str) -> bool:
    """Whether a link's own text states this month's end, as "31 October 2026" or "31102026".

    A day before the 28th beside the month marks a fortnightly file, which does not count.
    """
    end = month_end(month)
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", urllib.parse.unquote(address).lower()).split())
    year = f"(?:{end.year}|{end.year % 100:02d})"
    names = {end.strftime("%B").lower(), end.strftime("%b").lower()} | ({"sept"} if end.month == 9 else set())
    day = r"(\d{1,2})(?:st|nd|rd|th)? "
    named = rf"(?<![a-z0-9])(?:{day})?(?:{'|'.join(sorted(names, key=len, reverse=True))}) ?(?:{day})?{year}(?!\d)"
    for match in re.finditer(named, text):
        if not any(found and int(found) < 28 for found in match.groups()):
            return True
    numbered = rf"(?<!\d)(?:2[89]|3[01]) ?{end.month:02d} ?{year}(?!\d)|(?<!\d){end.year} ?{end.month:02d} ?(?:2[89]|3[01])(?!\d)"
    return bool(re.search(numbered, text))


def file_name(address: str) -> str:
    """The file's own name: the last part of the path, or a query value when the path names a script."""
    parts = urllib.parse.urlsplit(address)
    options = [urllib.parse.unquote(parts.path.rsplit("/", 1)[-1])]
    options += [value for values in urllib.parse.parse_qs(parts.query).values() for value in values]
    chosen = next((option for option in options if option.lower().endswith(SUFFIXES)), options[0])
    # A decoded %2F must not move the file out of its month folder.
    return chosen.replace("\\", "/").rsplit("/", 1)[-1].lstrip(".") or "file"


def shape(address: str) -> str:
    """What stays the same in a file's name from month to month: its words, without dates, counters and ids."""
    name = file_name(address).lower()
    for suffix in SUFFIXES:
        name = name.removesuffix(suffix)
    words = re.split(r"[^a-z0-9]+", name)
    return " ".join(word for word in words if word and word not in MONTH_WORDS and not any(c.isdigit() for c in word))


def identity(address: str) -> tuple[str, str, str]:
    parts = urllib.parse.urlsplit(address)
    return parts.netloc.lower(), urllib.parse.unquote(parts.path), file_name(address)


def get(address: str) -> bytes:
    """A page's text. An empty answer is fine: the AMC then needs a visit."""
    return subprocess.run(["curl", "-sL", "--max-time", "60", "-A", AGENT, address], capture_output=True, check=False).stdout


def download(address: str) -> bytes | None:
    """A whole file, or None when the server refused it or the transfer was cut short."""
    done = subprocess.run(["curl", "-sSLf", "--retry", "2", "--max-time", "900", "-A", AGENT, address], capture_output=True, check=False)
    time.sleep(PAUSE)
    return done.stdout if done.returncode == 0 else None


def content_suffix(body: bytes) -> str | None:
    """The file type its bytes show, or None for anything that is not a whole spreadsheet or zip."""
    if body.startswith(b"\xd0\xcf\x11\xe0"):
        return ".xls"
    if not body.startswith(b"PK"):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            if archive.testzip() is not None:
                return None
            members = archive.namelist()
    except zipfile.BadZipFile:
        return None
    if "[Content_Types].xml" not in members:
        return ".zip"
    return ".xlsb" if "xl/workbook.bin" in members else ".xlsx"


def http_files(manifest: dict, month: str) -> list[str]:
    return [f["url"] for f in manifest["files"] if f["month"] == month and str(f.get("url", "")).startswith("http")]


def needed(manifest: dict, month: str) -> dict[str, tuple[str, str]]:
    """The files this month must have, as shape to the month and address of the file it follows.

    Every shape of the newest stored month before it, and every shape of any stored month after
    it, each following the nearest earlier month that has it, else the nearest later one. So a
    file one month could not get is still followed back past that month, and a scheme the AMC
    closed is not followed forward past the month after its last file.
    """
    months: dict[str, dict[str, str]] = defaultdict(dict)
    for f in manifest["files"]:
        if f["month"] != month and str(f.get("url", "")).startswith("http"):
            months[f["month"]][shape(f["url"])] = f["url"]
    earlier = sorted(known for known in months if known < month)
    later = sorted(known for known in months if known > month)
    shapes = set(months[earlier[-1]]) if earlier else set()
    shapes |= {name for known in later for name in months[known]}
    out: dict[str, tuple[str, str]] = {}
    for known in [*later[::-1], *earlier]:
        out |= {name: (known, address) for name, address in months[known].items() if name in shapes}
    return out


def followed(wanted: dict[str, tuple[str, str]]) -> str:
    """Which stored months the files were followed from, as "2026-09 for 12 and 2026-10 for 1"."""
    counts = Counter(known for known, _ in wanted.values())
    return " and ".join(f"{known} for {count}" for known, count in sorted(counts.items()))


def candidates(manifest: dict, month: str) -> dict[str, list[str]]:
    """Addresses that state the month and follow one of the files it needs, by shape."""
    wanted = needed(manifest, month)
    found = {predict(address, known, month) for known, address in wanted.values()}
    newest = max((f["month"] for f in manifest["files"]), default=month)
    for page in re.findall(r"https?://[^\s,;()]+", manifest.get("listing_url") or "")[:2]:
        text = html.unescape(get(page_for(page, newest, month)).decode("utf-8", "replace")).replace("\\/", "/")
        found |= {urllib.parse.urljoin(page, link.strip()) for link in FILE_LINK.findall(text)}
    out: dict[str, list[str]] = defaultdict(list)
    for address in sorted(found):
        # An address that also states the month before could be that month's file under an upload date or query string.
        if shape(address) and shape(address) in wanted and names_month(address, month) and not names_month(address, shift(month, -1)):
            out[shape(address)].append(address)
    return out


def month_files(data: pathlib.Path, slug: str, month: str) -> list[pathlib.Path]:
    folder = data / "raw" / slug / month
    return sorted(path for path in folder.rglob("*") if path.is_file()) if folder.is_dir() else []


def present(data: pathlib.Path, manifest: dict, month: str) -> set[str]:
    """Shapes of the files this month already has, fetched or saved by hand."""
    return {shape(address) for address in http_files(manifest, month)} | {shape(path.name) for path in month_files(data, manifest["slug"], month)}


def free_path(folder: pathlib.Path, name: str, digest: str) -> pathlib.Path:
    """A path in the folder that overwrites nothing."""
    path = folder / name
    return path if not path.exists() else folder / f"{path.stem}-{digest[:8]}{path.suffix}"


def entry(month: str, path: pathlib.Path, address: str, digest: str) -> dict:
    return {"month": month, "path": f"{month}/{path.name}", "url": address, "sha256": digest, "bytes": path.stat().st_size}


def store(data: pathlib.Path, manifest: dict, month: str, address: str) -> bool:
    """Download one file into the store and record it. False when the address gives no whole, new spreadsheet."""
    body = download(address)
    suffix = content_suffix(body) if body else None
    if body is None or suffix is None:
        return False
    digest = hashlib.sha256(body).hexdigest()
    if digest in {f.get("sha256") for f in manifest["files"]}:
        # The same bytes as a stored file: an earlier month served again.
        return False
    folder = data / "raw" / manifest["slug"] / month
    folder.mkdir(parents=True, exist_ok=True)
    name = file_name(address)
    path = free_path(folder, name if name.lower().endswith(SUFFIXES) else name + suffix, digest)
    path.write_bytes(body)
    manifest["files"].append(entry(month, path, address, digest))
    if suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                inner_name = pathlib.PurePosixPath(member.filename).name
                if member.is_dir() or not inner_name:
                    continue
                inner_body = archive.read(member)
                inner_digest = hashlib.sha256(inner_body).hexdigest()
                inner = free_path(folder, inner_name, inner_digest)
                inner.write_bytes(inner_body)
                manifest["files"].append(entry(month, inner, f"extracted from {month}/{path.name}", inner_digest))
    return True


def unlisted(data: pathlib.Path, manifest_path: pathlib.Path, manifest: dict) -> list[pathlib.Path]:
    """Files in a month folder that the manifest does not record."""
    listed = {item["path"] for item in manifest["files"]}
    months = [folder.name for folder in manifest_path.parent.iterdir() if folder.is_dir() and MONTH_FOLDER.fullmatch(folder.name)]
    return [path for month in sorted(months) for path in month_files(data, manifest["slug"], month) if str(path.relative_to(manifest_path.parent)) not in listed]


def record(data: pathlib.Path, manifests: list[tuple[pathlib.Path, dict]]) -> int:
    added = 0
    for manifest_path, manifest in manifests:
        new = unlisted(data, manifest_path, manifest)
        for path in new:
            relative = path.relative_to(manifest_path.parent)
            manifest["files"].append(
                {"month": relative.parts[0], "path": str(relative), "url": f"saved by hand or unzipped, recorded {datetime.date.today()}", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
            )
        if new:
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
            added += len(new)
    print(f"recorded {added} files that no manifest listed")
    return 0


def verify(data: pathlib.Path, manifests: list[tuple[pathlib.Path, dict]]) -> int:
    files = wrong = loose = 0
    for manifest_path, manifest in manifests:
        paths = [item["path"] for item in manifest["files"]]
        if len(paths) != len(set(paths)):
            wrong += 1
            print(f"  {manifest['slug']}: the manifest records one path more than once")
        for item in manifest["files"]:
            files += 1
            stored = manifest_path.parent / item["path"]
            if not stored.exists() or (item.get("sha256") and hashlib.sha256(stored.read_bytes()).hexdigest() != item["sha256"]):
                wrong += 1
                print(f"  {manifest['slug']}: {item['path']} is missing or differs from its manifest")
        extra = unlisted(data, manifest_path, manifest)
        if extra:
            loose += len(extra)
            print(f"  {manifest['slug']}: {len(extra)} files are in no manifest, such as {extra[0].name}")
    print(f"store: {files} files recorded in {len(manifests)} manifests, {wrong} missing or changed, {loose} on disk but unrecorded")
    if loose:
        print("  run with --record to add the unrecorded files")
    return 1 if wrong or loose else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=pathlib.Path, required=True)
    parser.add_argument("--month")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--only", help="one AMC slug")
    args = parser.parse_args()

    manifests = [(path, json.loads(path.read_text())) for path in sorted((args.data / "raw").glob("*/manifest.json"))]
    if args.only:
        manifests = [(path, manifest) for path, manifest in manifests if manifest["slug"] == args.only]
    if args.record:
        return record(args.data, manifests)
    if args.verify:
        return verify(args.data, manifests)
    if not args.month:
        parser.error("--month is required unless --record or --verify is given")

    reached, visit = [], []
    for path, manifest in manifests:
        slug = manifest["slug"]
        page = manifest.get("listing_url") or "no page on file"
        if slug in MAC_ONLY:
            if not args.check and not month_files(args.data, slug, args.month):
                visit.append(f"{slug} (Mac fetch only): {page}")
            continue
        if args.check:
            have = set(http_files(manifest, args.month))
            if not have:
                continue
            found = {identity(address) for addresses in candidates(manifest, args.month).values() for address in addresses}
            hit = sum(1 for address in have if identity(address) in found)
            (reached if hit == len(have) else visit).append(f"{slug} ({hit} of {len(have)} files)")
            continue
        wanted = needed(manifest, args.month)
        if not wanted:
            if not present(args.data, manifest, args.month):
                visit.append(f"{slug} (no stored month to follow): {page}")
            continue
        missing = wanted.keys() - present(args.data, manifest, args.month)
        if missing:
            found = candidates(manifest, args.month)
            fetched = [name for name in sorted(missing) if any(store(args.data, manifest, args.month, address) for address in found.get(name, []))]
            if fetched:
                path.write_text(json.dumps(manifest, indent=2) + "\n")
            missing = wanted.keys() - present(args.data, manifest, args.month)
        line = f"{slug} ({len(wanted) - len(missing)} of {len(wanted)} files have a match, following {followed(wanted)})"
        if missing:
            visit.append(f"{line}: {page}")
        else:
            reached.append(line)
    verb = "would be reached" if args.check else "in the store"
    print(f"{args.month}: {len(reached)} AMCs {verb}, {len(visit)} need a visit")
    for line in reached:
        print(f"  ok     {line}")
    for line in visit:
        print(f"  visit  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
