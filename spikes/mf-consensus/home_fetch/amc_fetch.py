# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright==1.64.1"]
# ///
"""Download the seven blocked AMCs' monthly portfolio files on Kushagra's Mac and copy them to
the VPS store.

    uv run amc_fetch.py                  # the month just ended
    uv run amc_fetch.py --check          # open each page, say what it would download
    uv run amc_fetch.py --month 2026-11 --only groww

Kotak, LIC, WhiteOak, Edelweiss, Bajaj Finserv, Groww and Navi refuse the VPS, so this runs
from his home connection in his installed Google Chrome, doing what he does by hand: open the
AMC's portfolio page, pick the month, click the file. It opens each page at most once a day for a
month, only for an AMC the VPS does not yet hold for that month, and from the LaunchAgent
(--scheduled) only when it starts between 07:00 and 11:00. A page that shows a bot challenge or
an error is recorded as blocked for the run; nothing here tries to get past it.

Nothing is downloaded until the page lists every file the AMC needs. An AMC's files are copied
only when each one is a real spreadsheet and they are as many different files as it needs, and
they land in raw/<slug>/<month>/ in one move, so the store and the monthly reminder never see
half an AMC. Then run_month.sh --if-late on the VPS rebuilds the month if a build of it already
ran without these files. Otherwise the monthly run takes them.
"""

import argparse
import calendar
import contextlib
import datetime
import hashlib
import io
import json
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple

HOST = "kushagra-vps"
# Paths on the VPS, relative to the home directory ssh starts in.
REPO = "code/alphapulse"
STORE = f"{REPO}/.data/mf-consensus"
LOGS = Path.home() / "Library/Logs/alphapulse-amc-fetch"
PROFILE = Path.home() / "Library/Application Support/alphapulse-amc-fetch/chrome-profile"
STAGING = Path.home() / "Library/Caches/alphapulse-amc-fetch"
MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20")
# Pages of a paged list read before giving up on a file.
MAX_VIEWS = 5
# A scheduled run opens pages only when it starts in this window of local time.
MORNING = (datetime.time(7), datetime.time(11))


class Link(NamedTuple):
    """Something on a page a person could click: its label and, for a plain link, its address."""

    text: str
    href: str


@dataclass(frozen=True)
class Want:
    """One file an AMC's month needs. `pattern` and `avoid` are read against the link's label and
    file name with case, spaces and punctuation taken out, and & read as "and"."""

    name: str
    pattern: str
    avoid: str = ""
    first_month: str = ""


@dataclass(frozen=True)
class Amc:
    slug: str
    page: str
    wants: tuple[Want, ...]
    # What a person does on the page before the files show: a tab, a section, a dropdown.
    show: Callable[[Any, list[str]], None] | None = None
    filtered: bool = False
    walk: Callable[[Any, str, tuple[Want, ...]], Iterator[int]] | None = None

    def wants_for(self, month: str) -> tuple[Want, ...]:
        return tuple(want for want in self.wants if want.first_month <= month)


class Status(StrEnum):
    PRESENT = "already on the VPS"
    VISITED_TODAY = "page already opened today"
    BLOCKED = "blocked"
    INCOMPLETE = "not every file found"
    BAD_FILE = "a download was not a spreadsheet"
    SAME_FILE = "two downloads were the same file"
    FAILED = "failed"
    WOULD_DOWNLOAD = "would download"
    DOWNLOADED = "downloaded"
    STORED = "stored on the VPS"


@dataclass
class Visit:
    slug: str
    status: Status
    detail: str = ""
    files: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)


def shift(month: str, by: int) -> str:
    year, index = divmod(int(month[:4]) * 12 + int(month[5:]) - 1 + by, 12)
    return f"{year}-{index + 1:02d}"


def last_month(today: datetime.date) -> str:
    return shift(f"{today:%Y-%m}", -1)


def month_end(month: str) -> datetime.date:
    year, number = int(month[:4]), int(month[5:])
    return datetime.date(year, number, calendar.monthrange(year, number)[1])


def month_words(number: int) -> set[str]:
    words = {calendar.month_name[number].lower(), calendar.month_abbr[number].lower()}
    return words | ({"sept"} if number == 9 else set())


def year_forms(month: str) -> set[str]:
    """The calendar year and the April-to-March financial year, as a year dropdown writes them."""
    end = month_end(month)
    start = end.year if end.month >= 4 else end.year - 1
    long, short = f"{start}{start + 1}", f"{start % 100:02d}{(start + 1) % 100:02d}"
    middle = f"{start}{(start + 1) % 100:02d}"
    return {str(end.year), long, middle, short, f"fy{long}", f"fy{middle}", f"fy{short}"}


def file_name(href: str) -> str:
    return urllib.parse.unquote(urllib.parse.urlsplit(href).path.rsplit("/", 1)[-1])


def label(link: Link) -> str:
    return f"{link.text} {file_name(link.href)}"


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("&", "and"))


def tokens(text: str) -> list[str]:
    """Words and numbers, split also where a name runs words or a date together."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", urllib.parse.unquote(text))
    text = re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", text)
    found = re.findall(r"[a-z]+|\d+", text.lower())
    return [
        word
        for i, word in enumerate(found)
        if not (word in ("st", "nd", "rd", "th") and i and found[i - 1].isdigit())
    ]


def names_month(text: str, month: str) -> bool:
    """Whether the text dates a file to this month's end: "31 Oct 2026", "October2026", "Sep_26".

    A day before the 28th beside the month marks a mid-month file, which does not count.
    """
    end = month_end(month)
    words, year, short = month_words(end.month), str(end.year), f"{end.year % 100:02d}"
    found = tokens(text)
    for i, word in enumerate(found):
        if word not in words:
            continue
        before, after = found[max(0, i - 2) : i], found[i + 1 : i + 3]
        if year in before + after:
            days = before[-1:] + after[:1]
        elif after[:1] == [short] and not (
            len(after) > 1 and len(after[1]) == 4 and after[1].isdigit()
        ):
            # The number after the month is the year here, so only the one before can be a day.
            days = before[-1:]
        else:
            continue
        if not any(day.isdigit() and len(day) <= 2 and int(day) < 28 for day in days):
            return True
    return False


SPREADSHEET_LINK = re.compile(r"\.(xlsx|xls)$", re.IGNORECASE)
OTHER_DOCUMENT = re.compile(r"\.(pdf|docx?|pptx?|csv|jpe?g|png)$", re.IGNORECASE)


def preference(link: Link) -> int:
    name = file_name(link.href).lower()
    return 0 if name.endswith(".xlsx") else 1 if name.endswith(".xls") else 2


def match(wants: Iterable[Want], links: Iterable[Link], month: str) -> dict[str, Link]:
    """The link each want takes this month, keyed by the want's name. A want with no link is left out."""
    usable = [
        link
        for link in links
        if not OTHER_DOCUMENT.search(file_name(link.href))
        and squash(link.text) != "pdf"
        and names_month(label(link), month)
    ]
    chosen: dict[str, Link] = {}
    for want in wants:
        hits = [
            link
            for link in usable
            if re.search(want.pattern, squash(label(link)))
            and not (want.avoid and re.search(want.avoid, squash(label(link))))
        ]
        if hits:
            chosen[want.name] = min(hits, key=preference)
    return chosen


def spreadsheet_suffix(body: bytes) -> str | None:
    """.xlsx or .xls when the bytes are a whole workbook, None for anything else, such as an HTML page."""
    if body.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return ".xls"
    if not body.startswith(b"PK\x03\x04"):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            members = set(archive.namelist())
            if archive.testzip() is not None:
                return None
    except zipfile.BadZipFile:
        return None
    return ".xlsx" if "[Content_Types].xml" in members and "xl/workbook.xml" in members else None


CHALLENGES = (
    (re.compile(r"perfdrive\.com|radware", re.IGNORECASE), "Radware bot check"),
    (
        re.compile(
            r"attention required!? \| cloudflare|just a moment\.\.\.|cf-chl|challenges\.cloudflare\.com",
            re.IGNORECASE,
        ),
        "Cloudflare challenge",
    ),
    (
        re.compile(r"the request could not be satisfied|request blocked", re.IGNORECASE),
        "CloudFront block",
    ),
    (
        re.compile(
            r"access denied.{0,400}reference ?#|errors\.edgesuite\.net", re.IGNORECASE | re.DOTALL
        ),
        "Akamai block",
    ),
)
CAPTCHA = re.compile(r"captcha", re.IGNORECASE)
# What a page says when it asks for a captcha, as against a form's "protected by reCAPTCHA" note.
CAPTCHA_ASK = re.compile(
    r"\b(solve|complete|enter|type)\b.{0,60}captcha|verify (that )?you are (a )?human|are you a robot",
    re.IGNORECASE | re.DOTALL,
)
# A challenge page says little else; an AMC's page says much more.
SHORT_PAGE = 1000


def challenge(url: str, status: int | None, title: str, text: str) -> str | None:
    """Why a page is not the AMC's page: a bot check, a block or an error. None when it looks like the page."""
    seen = f"{url}\n{title}\n{text[:5000]}"
    for pattern, name in CHALLENGES:
        if pattern.search(seen):
            return name
    if (
        CAPTCHA.search(title)
        or CAPTCHA_ASK.search(text[:5000])
        or (len(text.strip()) < SHORT_PAGE and CAPTCHA.search(text))
    ):
        return "captcha"
    if status is not None and status >= 400:
        return f"HTTP {status}"
    return None


def presence_script(slugs: Iterable[str], month: str) -> str:
    """A shell command that prints each slug whose month folder holds a file."""
    lines = [f"cd {shlex.quote(STORE)} || exit 3"]
    for slug in slugs:
        folder = shlex.quote(f"raw/{slug}/{month}")
        lines.append(f'[ -n "$(ls -A {folder} 2>/dev/null)" ] && echo {shlex.quote(slug)}')
    lines.append("exit 0")
    return "\n".join(lines)


def visit_key(month: str, slug: str) -> str:
    return f"{month} {slug}"


def to_visit(
    amcs: Iterable[Amc],
    present: set[str],
    visited: dict[str, str],
    today: datetime.date,
    month: str,
) -> tuple[list[Amc], list[Visit]]:
    """The AMCs to open today, and a line for each one left alone."""
    todo, skipped = [], []
    for amc in amcs:
        if amc.slug in present:
            skipped.append(Visit(amc.slug, Status.PRESENT))
        elif visited.get(visit_key(month, amc.slug)) == today.isoformat():
            skipped.append(Visit(amc.slug, Status.VISITED_TODAY, "the next run opens it again"))
        else:
            todo.append(amc)
    return todo, skipped


# The move is one rename, which replaces an empty month folder and fails on one that holds a file,
# so these files never land inside another copy's folder. The files are then touched, so
# run_month.sh --if-late sees when they landed and not when they were downloaded.
STORE_SCRIPT = """set -eu
store="$1" slug="$2" month="$3"
stage="$store/incoming/$slug-$month"
dest="$store/raw/$slug/$month"
rm -rf "$stage"
mkdir -p "$stage" "$store/raw/$slug"
tar -xf - -C "$stage"
if mv -T "$stage" "$dest" 2>/dev/null; then
    find "$dest" -type f -exec touch {} +
    echo stored
    exit 0
fi
rm -rf "$stage"
if [ -n "$(ls -A "$dest" 2>/dev/null)" ]; then echo present; exit 0; fi
echo "could not move $slug's files into $dest" >&2
exit 1
"""


def ssh(
    command: str, data: bytes | None = None, timeout: int = 120
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [*SSH, HOST, command], input=data, capture_output=True, timeout=timeout, check=False
    )


def vps_presence(slugs: list[str], month: str) -> set[str]:
    done = ssh(presence_script(slugs, month))
    if done.returncode != 0:
        raise RuntimeError(
            f"ssh {HOST} failed ({done.returncode}): {done.stderr.decode(errors='replace').strip()[:300]}"
        )
    return {line.strip() for line in done.stdout.decode().splitlines() if line.strip()}


def upload(slug: str, month: str, files: list[Path]) -> str:
    """Copies one AMC's files into raw/<slug>/<month>/ in one move. Returns 'stored', or 'present'
    when the folder filled meanwhile, in which case nothing there is touched."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for path in files:
            archive.add(path, arcname=path.name)
    command = (
        "sh -c "
        + shlex.quote(STORE_SCRIPT)
        + " _ "
        + " ".join(shlex.quote(x) for x in (STORE, slug, month))
    )
    done = ssh(command, buffer.getvalue(), timeout=600)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.decode(errors="replace").strip()[:300])
    return done.stdout.decode().strip()


def rebuild(month: str) -> tuple[bool, str]:
    """Asks the VPS to build the month again if a build already ran without these files. The VPS
    decides, under the lock its builds share, so a build running now is waited for."""
    command = (
        f'export PATH="$HOME/.local/bin:$PATH" && cd {shlex.quote(REPO + "/spikes/mf-consensus")} && '
        f"./run_month.sh --if-late ../../.data/mf-consensus {month} {shift(month, -1)}"
    )
    done = ssh(command, timeout=3600)
    tail = "\n".join(
        (done.stdout + done.stderr).decode(errors="replace").strip().splitlines()[-15:]
    )
    return done.returncode == 0, tail


# Every element a person could click, with its own label and, when that label is only "Download"
# or an icon, the text of the row around it.
COLLECT = """(elements) => elements.map((el) => {
  const own = [el.innerText || '', el.getAttribute('aria-label') || '', el.getAttribute('title') || ''].join(' ').trim();
  let row = '';
  for (let up = el.parentElement; up && up !== document.body; up = up.parentElement) {
    const text = (up.innerText || '').trim();
    if (text.length > (el.innerText || '').trim().length + 2) { row = text.length <= 400 ? text : ''; break; }
  }
  const visible = !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  return {own, row, href: typeof el.href === 'string' ? el.href : '', visible};
})"""
CLICKABLE = "a, button, [role=button]"


def links_on(page: Any) -> list[tuple[Any, Link]]:
    """Each element a person could click, with what it says. The labels are read from the same
    elements that are clicked, so an element in a shadow root cannot shift a click onto its
    neighbour. A hidden element with no address is left out: nothing can open it."""
    handles = page.locator(CLICKABLE).element_handles()
    found = []
    for handle, item in zip(handles, page.evaluate(COLLECT, handles), strict=True):
        if not item["visible"] and not item["href"].startswith(("http://", "https://")):
            continue
        own = " ".join(item["own"].split())
        generic = len(squash(own + file_name(item["href"]))) < 12
        text = f"{own} {' '.join(item['row'].split())}" if generic else own
        found.append((handle, Link(text, item["href"])))
    return found


def settle(page: Any, timeout: int = 15_000) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=timeout)
    except Exception:
        page.wait_for_timeout(2_000)


def click(page: Any, target: Any, what: str, notes: list[str]) -> bool:
    """Clicks the first visible element the locator finds, as a person clicks a tab or a heading."""
    for element in target.all():
        if element.is_visible():
            element.click()
            settle(page)
            return True
    notes.append(f"nothing visible: {what}")
    return False


def wait_visible(target: Any, timeout: int) -> bool:
    from playwright.sync_api import TimeoutError as BrowserTimeout

    try:
        target.wait_for(timeout=timeout)
    except BrowserTimeout:
        return False
    return True


def choose(page: Any, option: re.Pattern[str], notes: list[str], opener: str | None = None) -> bool:
    """Picks an option in a dropdown, a native one or one drawn by the page's script."""
    for select in page.locator("select").all():
        if not select.is_visible():
            continue
        for text in select.locator("option").all_inner_texts():
            if option.search(text):
                select.select_option(label=text.strip())
                settle(page)
                return True
    shown = page.get_by_text(option)
    if any(element.is_visible() for element in shown.all()):
        return click(page, shown, option.pattern, notes)
    if opener:
        for trigger in page.get_by_text(opener, exact=True).all()[:8]:
            if trigger.is_visible():
                trigger.click()
                page.wait_for_timeout(1_000)
                if any(element.is_visible() for element in shown.all()):
                    return click(page, shown, option.pattern, notes)
    notes.append(f"no dropdown offers {option.pattern!r}")
    return False


def pick_native(page: Any, wanted: set[str], scope: Any | None = None) -> bool:
    """Picks the wanted value in every visible native dropdown that offers it."""
    picked = False
    for select in (page if scope is None else scope).locator("select").all():
        if not select.is_visible():
            continue
        for text in select.locator("option").all_inner_texts():
            if squash(text) in wanted:
                try:
                    select.select_option(label=text.strip(), timeout=10_000)
                except Exception:
                    continue
                picked = True
                settle(page)
                break
    return picked


# Dropdowns a page's script draws, such as Angular Material's mat-select, and their options.
DRAWN_DROPDOWN = (
    "[role=combobox], [aria-haspopup=listbox], mat-select, button.select_active_option_class"
)
DRAWN_OPTION = "[role=option], mat-option"


def pick_drawn(page: Any, wanted: set[str]) -> bool:
    """Opens each visible dropdown the page draws and clicks the option that names the wanted value,
    as a person would."""
    for control in page.locator(DRAWN_DROPDOWN).all():
        if not control.is_visible():
            continue
        try:
            control.click(timeout=5_000)
        except Exception:
            continue
        page.wait_for_timeout(500)
        for option in page.locator(DRAWN_OPTION).all():
            if option.is_visible() and squash(option.inner_text()) in wanted:
                option.click()
                settle(page)
                return True
        page.keyboard.press("Escape")
    return False


def fill_filters(page: Any, month: str) -> bool:
    """Picks the month's year, then the month, in the dropdowns that offer them, and presses the
    form's submit button if there is one. True when it picked anything."""
    picked = False
    for wanted in (year_forms(month), month_words(month_end(month).month)):
        if pick_native(page, wanted) or pick_drawn(page, wanted):
            picked = True
    if picked:
        for button in page.get_by_role(
            "button", name=re.compile(r"^\s*(submit|search|go|apply|view)\s*$", re.IGNORECASE)
        ).all():
            if button.is_visible():
                button.click()
                settle(page)
                break
    return picked


def next_view(page: Any) -> bool:
    pattern = re.compile(r"^\s*(next|next page|›|»|>)\s*$", re.IGNORECASE)
    for control in [
        *page.get_by_role("button", name=pattern).all(),
        *page.get_by_role("link", name=pattern).all(),
    ]:
        if control.is_visible() and control.is_enabled():
            control.click()
            settle(page)
            return True
    return False


def safe_name(suggested: str, fallback: str) -> str:
    """The site's name for a download as one plain file name, or the link's words when the site
    gives none."""
    for name in (suggested.replace("\\", "/").rsplit("/", 1)[-1], fallback):
        name = " ".join(re.sub(r'[\x00-\x1f/\\:*?"<>|]+', " ", name).split()).lstrip(". ")
        if name:
            return name[:150].strip()
    return "download"


def free_path(folder: Path, name: str) -> Path:
    """A path in the folder for the name that no file holds yet."""
    path, number = folder / name, 2
    while path.exists():
        path = folder / f"{Path(name).stem}-{number}{Path(name).suffix}"
        number += 1
    return path


def download(page: Any, element: Any, link: Link, folder: Path) -> Path:
    """Clicks the element as a person would and saves what the browser downloads under the site's
    name, or a name like it when another file already has that one."""
    if element.is_visible():
        # A link that opens a new tab downloads in this one instead, so the download is seen here.
        element.evaluate("el => el.removeAttribute('target')")
        with page.expect_download(timeout=120_000) as caught:
            element.click()
    else:
        with page.expect_download(timeout=120_000) as caught:
            try:
                page.goto(link.href, referer=page.url)
            except Exception as error:
                if "download is starting" not in str(error).lower():
                    raise
    saved = caught.value
    path = free_path(folder, safe_name(saved.suggested_filename, file_name(link.href) or link.text))
    saved.save_as(path)
    return path


def open_page(page: Any, amc: Amc, notes: list[str]) -> str | None:
    """Opens the AMC's page and does what a person does there before the files show. Returns what
    blocked the page, if anything did."""
    response = page.goto(amc.page, wait_until="domcontentloaded", timeout=90_000)
    settle(page)
    blocked = challenge(
        page.url, response.status if response else None, page.title(), page.inner_text("body")
    )
    if not blocked and amc.show:
        amc.show(page, notes)
    return blocked


def views(page: Any, amc: Amc, month: str) -> Iterator[int]:
    """Shows each view of the file list a person would read, in turn, and numbers it: the month's
    list and each further page of it, then the same for the next month, since some sites file a
    month under the month it was published in."""
    if amc.walk:
        yield from amc.walk(page, month, amc.wants_for(month))
        return
    number = 0
    for attempt in (month, shift(month, 1)) if amc.filtered else (month,):
        picked = fill_filters(page, attempt) if amc.filtered else False
        for _ in range(MAX_VIEWS):
            yield number
            number += 1
            if not next_view(page):
                break
        if not picked:
            break


def visit(page: Any, amc: Amc, month: str, folder: Path, check: bool) -> Visit:
    """Finds every file the AMC's month needs, and only then downloads them, so a month the page
    does not fully list yet costs no download."""
    notes: list[str] = []
    blocked = open_page(page, amc, notes)
    if blocked:
        return Visit(amc.slug, Status.BLOCKED, blocked)
    wants = amc.wants_for(month)
    taken: dict[str, Link] = {}
    found_in: dict[str, int] = {}
    seen: list[str] = []
    last = 0
    for last in views(page, amc, month):
        blocked = challenge(page.url, None, page.title(), page.inner_text("body"))
        if blocked:
            return Visit(amc.slug, Status.BLOCKED, blocked)
        on_page = [link for _, link in links_on(page)]
        seen += [
            f"{link.text} {link.href}".strip()
            for link in on_page
            if SPREADSHEET_LINK.search(file_name(link.href)) or "portfolio" in link.text.lower()
        ]
        remaining = [want for want in wants if want.name not in taken]
        for name, link in match(remaining, on_page, month).items():
            taken[name], found_in[name] = link, last
        if len(taken) == len(wants):
            break
    missing = [want.name for want in wants if want.name not in taken]
    if missing:
        return Visit(
            amc.slug,
            Status.INCOMPLETE,
            "; ".join(notes),
            missing=missing,
            seen=list(dict.fromkeys(seen))[:40],
        )
    if check:
        return Visit(
            amc.slug,
            Status.WOULD_DOWNLOAD,
            files=[f"{name}: {link.text} {link.href}".strip() for name, link in taken.items()],
        )
    walk: Iterable[int] = [last]
    if set(found_in.values()) != {last}:
        # Some files were on an earlier view, so the page is read again from the start.
        blocked = open_page(page, amc, notes)
        if blocked:
            return Visit(amc.slug, Status.BLOCKED, blocked)
        walk = views(page, amc, month)
    files: list[Path] = []
    for number in walk:
        for name in [name for name, view in found_in.items() if view == number]:
            # Found again each time, since a download can redraw the list.
            element = next((el for el, link in links_on(page) if link == taken[name]), None)
            if element is None:
                return Visit(amc.slug, Status.INCOMPLETE, f"{name} left the page", missing=[name])
            files.append(download(page, element, taken[name], folder))
            blocked = challenge(page.url, None, page.title(), page.inner_text("body"))
            if blocked:
                return Visit(amc.slug, Status.BLOCKED, f"{blocked} after a download")
        if len(files) == len(wants):
            break
    if len(files) < len(wants):
        return Visit(
            amc.slug, Status.INCOMPLETE, "the page changed between reading and downloading"
        )
    stored, digests = [], set()
    for path in files:
        body = path.read_bytes()
        suffix = spreadsheet_suffix(body)
        if suffix is None:
            return Visit(amc.slug, Status.BAD_FILE, f"{path.name} is not an xlsx or xls workbook")
        if path.suffix.lower() != suffix:
            stem = path.stem if path.suffix.lower() in (".xls", ".xlsx") else path.name
            path = path.rename(free_path(folder, stem + suffix))
        digests.add(hashlib.sha256(body).hexdigest())
        stored.append(path.name)
    if len(digests) < len(wants):
        return Visit(
            amc.slug,
            Status.SAME_FILE,
            f"{len(wants)} files wanted, but the downloads hold {len(digests)} different ones",
        )
    return Visit(amc.slug, Status.DOWNLOADED, files=stored)


def kotak(page: Any, notes: list[str]) -> None:
    choose(
        page,
        re.compile(r"Consolidated\s*&\s*Fortnightly Portfolio", re.IGNORECASE),
        notes,
        opener="Please Select",
    )


def lic(page: Any, notes: list[str]) -> None:
    if click(page, page.locator("a.consolidated-tab"), "the Consolidated Portfolio tab", notes):
        page.locator("select.consolidated_type").select_option(
            label="Monthly Portfolio", timeout=15_000
        )


def lic_views(page: Any, month: str, _wants: tuple[Want, ...]) -> Iterator[int]:
    for step, filing_month in enumerate((month, shift(month, 1))):
        month_number = month_end(filing_month).month
        for control, wanted in (
            ("year", year_forms(filing_month)),
            ("month", month_words(month_number)),
        ):
            select = page.locator(f"select.consolidated_{control}")
            options = select.locator('option:not([value=""])')
            options.first.wait_for(state="attached", timeout=10_000)
            option = next((o for o in options.all() if squash(o.inner_text()) in wanted), None)
            if option is None:
                break
            value = option.get_attribute("value")
            if select.input_value() != value:
                select.select_option(value=value)
        else:
            page.locator("button.consolidated-submit-btn").click()
            named_month = calendar.month_name[month_number]
            title = re.compile(rf"Monthly Portfolio Equity.*\b{named_month}\b", re.IGNORECASE)
            wait_visible(page.get_by_role("link", name=title).first, 6_000)
            yield step


def edelweiss(page: Any, notes: list[str]) -> None:
    tab = page.locator(
        "li.tabmenu", has_text=re.compile(r"Portfolio of scheme\(s\)", re.IGNORECASE)
    )
    if click(page, tab, "the Portfolio of scheme(s) tab", notes):
        monthly = page.locator(
            "ul.innerDownloadTabs li",
            has_text=re.compile(r"Monthly Portfolio and Risk", re.IGNORECASE),
        ).filter(visible=True)
        monthly.first.wait_for(timeout=20_000)
        click(page, monthly, "the Monthly Portfolio and Risk-o-Meter tab", notes)


def bajaj(page: Any, notes: list[str]) -> None:
    click(page, page.locator('li[data-tab="portfolio"] a'), "the Portfolio tab", notes)
    section = page.locator(
        ".bd-accordion:not(.open) > .bd-accordion-header", has_text="Monthly Portfolio"
    )
    if section.count():
        click(page, section, "the Monthly Portfolio section", notes)


def bajaj_views(page: Any, month: str, _wants: tuple[Want, ...]) -> Iterator[int]:
    section = page.locator(
        ".bd-accordion.open",
        has=page.locator(".bd-accordion-header", has_text="Monthly Portfolio"),
    )
    for step, filing_month in enumerate((month, shift(month, 1))):
        pick_native(page, year_forms(filing_month), section)
        pick_native(page, month_words(month_end(filing_month).month), section)
        yield step


def whiteoak(page: Any, notes: list[str]) -> None:
    click(page, page.get_by_text("Monthly", exact=True), "the Monthly tab", notes)


def whiteoak_views(page: Any, month: str, wants: tuple[Want, ...]) -> Iterator[int]:
    tabs = page.locator('button[role="tab"][id^="tab-whiteoak_capital_"]')
    categories = [(tab, tab.inner_text()) for tab in tabs.all()]
    step = 0
    for want in wants:
        category = next(
            ((tab, title) for tab, title in categories if re.search(want.pattern, squash(title))),
            None,
        )
        if category is None:
            continue
        tab, title = category
        tab.click()
        downloads = page.get_by_role(
            "button", name=re.compile(rf"^Download {re.escape(title)}.*Monthly", re.IGNORECASE)
        )
        if not wait_visible(downloads.first, 8_000):
            yield step
            step += 1
            continue
        for _ in range(MAX_VIEWS):
            yield step
            step += 1
            labels = downloads.evaluate_all(
                'buttons => buttons.map(button => button.getAttribute("aria-label"))'
            )
            if any(names_month(label, month) for label in labels):
                break
            if not next_view(page):
                break


def navi(page: Any, notes: list[str]) -> None:
    if not page.locator('[data-item="portfolio_portfolio-monthly"] select').first.is_visible():
        click(page, page.get_by_text("Monthly", exact=True), "the Monthly section", notes)


def navi_views(page: Any, month: str, _wants: tuple[Want, ...]) -> Iterator[int]:
    for step, filing_month in enumerate((shift(month, 1), month)):
        if not fill_filters(page, filing_month):
            return
        flexi_cap = page.get_by_text(re.compile(r"^Navi Flexi Cap Fund\b", re.IGNORECASE))
        wait_visible(flexi_cap.first, 8_000)
        yield step


def scheme(
    name: str, pattern: str, avoid: str = r"^share|fortnight|halfyear", *, first_month: str = ""
) -> Want:
    return Want(name, pattern, avoid, first_month)


AMCS = (
    Amc(
        "kotak-mahindra",
        "https://www.kotakmf.com/Information/forms-and-downloads",
        (Want("consolidated SEBI portfolio", r"consolidated(sebi)?portfolio", r"fortnight"),),
        kotak,
        filtered=True,
    ),
    Amc(
        "lic",
        "https://www.licmf.com/downloads/monthly-portfolio",
        (Want("monthly equity portfolio", r"monthlyequityportfolio"),),
        lic,
        walk=lic_views,
    ),
    Amc(
        "whiteoak-capital",
        "https://mf.whiteoakamc.com/regulatory-disclosures/scheme-portfolios",
        (
            scheme("Banking and Financial Services", r"banking(and)?financial"),
            scheme("Consumption Opportunities", r"consumption", first_month="2026-02"),
            scheme("Digital Bharat", r"digitalbharat"),
            scheme("Dividend Yield", r"dividend", first_month="2026-08"),
            scheme("ELSS Tax Saver", r"elss"),
            scheme("ESG Best in Class", r"esg"),
            scheme("Flexi Cap", r"flexicap"),
            scheme("Large and Mid Cap", r"large(and)?midcap"),
            scheme("Large Cap", r"largecap"),
            scheme("Mid Cap", r"(?<!large)(?<!and)midcap"),
            scheme("Multi Cap", r"multicap"),
            scheme("Pharma and Healthcare", r"pharma"),
            scheme("Quality Equity", r"qualityequity"),
            scheme("Special Opportunities", r"specialopportunit"),
        ),
        whiteoak,
        walk=whiteoak_views,
    ),
    Amc(
        "edelweiss",
        "https://www.edelweissmf.com/statutory#Portfolio-of-Schemes",
        (Want("consolidated monthly portfolio", r"edelportfoliomonthlynotes"),),
        edelweiss,
        filtered=True,
    ),
    Amc(
        "bajaj-finserv",
        "https://www.bajajamc.com/downloads?statutory-disclosures=",
        (Want("consolidated monthly portfolio", r"mutualfundmonthlyportfolio"),),
        bajaj,
        walk=bajaj_views,
    ),
    Amc(
        "groww",
        "https://growwmf.in/statutory-disclosure/portfolio",
        (Want("consolidated monthly portfolio", r"monthlyportfolio", r"fortnight"),),
        filtered=True,
    ),
    Amc(
        "navi",
        "https://navi.com/mutual-fund/downloads/portfolio",
        (
            Want("Flexi Cap", r"naviflexicap"),
            Want("Large & Midcap", r"navilarge(and)?midcap"),
            Want("ELSS Tax Saver Nifty 50 Index", r"navielsstaxsavernifty50index"),
        ),
        navi,
        walk=navi_views,
    ),
)


def notify(message: str) -> None:
    if sys.platform == "darwin":
        script = (
            "-e",
            "on run argv",
            "-e",
            'display notification (item 1 of argv) with title "AlphaPulse AMC files"',
            "-e",
            "end run",
        )
        subprocess.run(["osascript", *script, message], check=False, capture_output=True)


def notice(month: str, results: list[Visit], after: str) -> str | None:
    """The notification for a run: what was stored, what the pages do not list yet and what could
    not be got. None when a run changed nothing and nothing went wrong."""
    stored = [r.slug for r in results if r.status is Status.STORED]
    unlisted = [r.slug for r in results if r.status is Status.INCOMPLETE]
    trouble = [
        r.slug
        for r in results
        if r.status in (Status.BLOCKED, Status.FAILED, Status.BAD_FILE, Status.SAME_FILE)
    ]
    parts = [
        *([f"stored {', '.join(stored)}"] if stored else []),
        *([f"not listed yet: {', '.join(unlisted)}"] if unlisted else []),
        *([f"could not get {', '.join(trouble)}"] if trouble else []),
        *(["the rebuild on the VPS FAILED"] if "FAILED" in after else []),
    ]
    return f"{month}: {'; '.join(parts)}. Report in {LOGS}." if parts else None


def render(
    month: str, check: bool, results: list[Visit], after: str, now: datetime.datetime
) -> str:
    lines = [
        f"{now:%Y-%m-%d %H:%M} AMC portfolio files for {month}{' (check only)' if check else ''}"
    ]
    for result in results:
        lines.append(
            f"  {result.slug}: {result.status}{f' ({result.detail})' if result.detail else ''}"
        )
        lines += [f"      {name}" for name in result.files]
        lines += [f"      missing: {name}" for name in result.missing]
        if result.missing and result.seen:
            lines.append("      files and portfolio links the page showed:")
            lines += [f"        {text[:200]}" for text in result.seen]
    if after:
        lines.append(after)
    return "\n".join(lines) + "\n"


def load_visits(path: Path) -> dict[str, str]:
    try:
        return dict(json.loads(path.read_text()))
    except (OSError, ValueError):
        return {}


@contextlib.contextmanager
def chrome() -> Iterator[Any]:
    """The installed Google Chrome, in a window, as it comes: no flags and no changed identity."""
    from playwright.sync_api import sync_playwright

    PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, accept_downloads=True
        )
        try:
            yield context
        finally:
            context.close()


def run(
    amcs: list[Amc],
    month: str,
    logs: Path,
    *,
    check: bool = False,
    scheduled: bool = False,
    now: datetime.datetime | None = None,
    browse: Callable[[], contextlib.AbstractContextManager[Any]] = chrome,
) -> int:
    now = now or datetime.datetime.now()
    today = now.date()

    def log(text: str) -> None:
        with (logs / f"{today}-{month}.txt").open("a") as file:
            file.write(text if text.endswith("\n") else text + "\n")
        print(text, end="" if text.endswith("\n") else "\n")

    if scheduled and not MORNING[0] <= now.time() < MORNING[1]:
        # launchd runs a missed run when the Mac wakes, which could put Chrome over a meeting.
        log(
            f"{now:%Y-%m-%d %H:%M} started outside {MORNING[0]:%H:%M} to {MORNING[1]:%H:%M}, as after a"
            " wake from sleep, so no page was opened. The next morning's run opens them."
        )
        return 0
    present: set[str] = set()
    if not check:
        try:
            present = vps_presence([amc.slug for amc in amcs], month)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            message = f"Could not reach the VPS, so no page was opened: {error}"
            log(message)
            notify(message)
            return 1
    visits_path = logs / "visits.json"
    visited = load_visits(visits_path)
    todo, results = to_visit(amcs, present, visited, today, month)
    if todo:
        with browse() as context:
            for amc in todo:
                if not check:
                    visited[visit_key(month, amc.slug)] = today.isoformat()
                    visits_path.write_text(json.dumps(visited, indent=1) + "\n")
                folder = STAGING / month / amc.slug
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir(parents=True)
                page = context.new_page()
                try:
                    result = visit(page, amc, month, folder, check)
                except Exception as error:
                    result = Visit(
                        amc.slug,
                        Status.FAILED,
                        f"{type(error).__name__}: {str(error).splitlines()[0][:200]}",
                    )
                if result.status in (
                    Status.BLOCKED,
                    Status.INCOMPLETE,
                    Status.FAILED,
                    Status.BAD_FILE,
                    Status.SAME_FILE,
                ):
                    try:
                        page.screenshot(path=str(logs / f"{today}-{amc.slug}.png"), full_page=True)
                    except Exception:
                        pass
                page.close()
                if result.status is Status.DOWNLOADED:
                    try:
                        outcome = upload(amc.slug, month, sorted(folder.iterdir()))
                        result.status = Status.STORED if outcome == "stored" else Status.PRESENT
                    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                        result.status, result.detail = (
                            Status.FAILED,
                            f"copy to the VPS failed: {error}",
                        )
                results.append(result)
    after = ""
    if any(result.status is Status.STORED for result in results):
        ok, tail = rebuild(month)
        after = f"run_month.sh --if-late on the VPS {'passed' if ok else 'FAILED'}:\n{tail}"
    log(render(month, check, sorted(results, key=lambda r: r.slug), after, now))
    message = None if check else notice(month, results, after)
    if message:
        notify(message)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--month", help="YYYY-MM, the month the portfolios are for. Default: the month just ended."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="open each page and print what would be downloaded, downloading nothing",
    )
    parser.add_argument("--only", choices=[amc.slug for amc in AMCS])
    parser.add_argument(
        "--scheduled",
        action="store_true",
        help=f"as the LaunchAgent runs it: open nothing outside {MORNING[0]:%H:%M} to {MORNING[1]:%H:%M}",
    )
    args = parser.parse_args()
    month = args.month or last_month(datetime.date.today())
    if not MONTH.fullmatch(month):
        parser.error("--month must be YYYY-MM")
    LOGS.mkdir(parents=True, exist_ok=True)
    return run(
        [amc for amc in AMCS if not args.only or amc.slug == args.only],
        month,
        LOGS,
        check=args.check,
        scheduled=args.scheduled,
    )


if __name__ == "__main__":
    sys.exit(main())
