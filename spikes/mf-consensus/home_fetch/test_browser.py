"""The browser half of amc_fetch.py against a local stand-in for the AMC pages: opening a page,
the steps before the list shows, the year and month dropdowns, clicking each file, and a block.

    AMC_FETCH_CHROMIUM=/path/to/chrome uv run --with pytest --with playwright==1.64.1 pytest test_browser.py

Skipped without AMC_FETCH_CHROMIUM. The Mac runs the installed Google Chrome instead.
"""

import contextlib
import datetime
import http.server
import io
import json
import os
import threading
import urllib.parse
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import amc_fetch
import pytest
from amc_fetch import AMCS, STORE, Amc, Status, Want, navi, run, scheme, visit, whiteoak

CHROMIUM = os.environ.get("AMC_FETCH_CHROMIUM")
pytestmark = pytest.mark.skipif(not CHROMIUM, reason="AMC_FETCH_CHROMIUM is not set")


def workbook(tag: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", f"<workbook>{tag}</workbook>")
    return buffer.getvalue()


# A closed list of two schemes whose buttons each save their file by script.
def buttons(save: str, mid: str, large_mid: str) -> str:
    return f"""<button onclick="document.getElementById('list').style.display='block'">Monthly</button>
      <div id="list" style="display:none">
      <div>WOC Mid Cap Fund_Oct 2026 <button aria-label="Download WOC Mid Cap Fund_Oct 2026" onclick="save('{mid}')">D</button></div>
      <div>WOC Large and Midcap Fund_Oct 2026 <button aria-label="Download WOC Large and Midcap Fund_Oct 2026" onclick="save('{large_mid}')">D</button></div></div>
      <script>function save(id) {{ fetch('/files/' + encodeURIComponent(id)).then(r => r.blob()).then(b => {{
        const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = {save}; a.click(); }}); }}</script>"""


NAVI_ROWS = """['Flexi_Cap', 'Large_Midcap', 'ELSS_Tax_Saver_Nifty_50_Index'].map(n =>
  `<div class="document-item"><h4>Navi ${n.replaceAll('_', ' ')} Fund 1st – 31st October 2026</h4><a href="/files/Navi_${n}_Fund_1st_31st_October_2026.xlsx">Download</a></div>`).join('')"""


PAGES = {
    # Plain links that open a new tab, as growwmf.in lists its files.
    "/groww": """<ul>
      <li><a target="_blank" href="/files/Fortnightly%20Portfolio%20-%20Oct%2031,%202026.xlsx">Fortnightly Portfolio - Oct 31, 2026.xlsx</a></li>
      <li><a target="_blank" href="/files/Monthly%20Portfolio-%20Oct%2031%202026.xlsx">Monthly Portfolio- Oct 31 2026.xlsx</a></li>
      <li><a target="_blank" href="/files/Monthly%20Portfolio-%20Sep%2030%202026.xlsx">Monthly Portfolio- Sep 30 2026.xlsx</a></li></ul>""",
    "/edelweiss-monthly": """<ul>
      <li class="tabmenu" onclick="tabs.hidden=false">Portfolio of scheme(s)</li></ul>
      <ul class="innerDownloadTabs" id="tabs" hidden>
        <li> Weekly Portfolio of selected schemes </li>
        <li onclick="document.body.append(monthly.content.cloneNode(true))"> Monthly Portfolio and Risk-o-Meter </li>
      </ul>
      <template id="monthly"><a href="/files/EDEL_Portfolio%20Monthly%20Notes%2031-Jan-2026.xlsx">
        Monthly Portfolio - January 31, 2026
      </a></template>""",
    "/bajaj-monthly": """<ul><li data-tab="portfolio"><a href="#portfolio">Portfolio</a></li></ul>
      <style>.bd-accordion:not(.open) .bd-accordion-body { height: 0; overflow: hidden; }</style>
      <div id="portfolio" class="bd-accordion open">
        <button class="bd-accordion-header" aria-expanded="false"
          onclick="this.parentElement.classList.toggle('open')">Monthly Portfolio</button>
        <div class="bd-accordion-body">
          <select><option>Select Year</option><option>2026</option></select>
          <select onchange="documents.append(january.content.cloneNode(true))"><option>Select Month</option><option>January</option></select>
          <div id="documents"></div>
        </div>
      </div>
      <template id="january">
        <a href="/files/bajaj_finserv_mutual_fund_monthly_portfolio_as_on_31_jan_2026.xlsx">Download</a>
      </template>""",
    # A tab, then buttons that fetch the file and save it under a name, as WhiteOak's page does.
    "/whiteoak": """<button onclick="document.getElementById('list').style.display='block'">Monthly</button>
      <div id="list" style="display:none">
      <div>WOC Mid Cap Fund_Oct 2026 <button aria-label="Download WOC Mid Cap Fund_Oct 2026" onclick="save('WOC Mid Cap Fund_Oct 2026.xlsx')">D</button></div>
      <div>WOC Large and Midcap Fund_Oct 2026 <button aria-label="Download WOC Large and Midcap Fund_Oct 2026" onclick="save('WOC Large and Midcap Fund_Oct 2026.xlsx')">D</button></div>
      <div>WOC Liquid Fund_Oct 2026 <button aria-label="Download WOC Liquid Fund_Oct 2026" onclick="save('WOC Liquid Fund_Oct 2026.xlsx')">D</button></div></div>
      <script>function save(name) { fetch('/files/' + encodeURIComponent(name)).then(r => r.blob()).then(b => {
        const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = name; a.click(); }); }</script>""",
    "/whiteoak-schemes": """<button onclick="tabs.hidden=false">Monthly</button>
      <div id="tabs" hidden>
        <button role="tab" id="tab-whiteoak_capital_mid_cap_fund" onclick="show('Mid Cap')">WhiteOak Capital Mid Cap Fund</button>
        <button role="tab" id="tab-whiteoak_capital_large_mid_cap_fund" onclick="show('Large &amp; Mid Cap')">WhiteOak Capital Large &amp; Mid Cap Fund</button>
      </div>
      <div id="out"></div>
      <script>function show(scheme) {
        const title = 'WhiteOak Capital ' + scheme + ' Fund Monthly Portfolio Disclosure - 31st January2026';
        out.innerHTML = '<button aria-label="Share ' + title + '">Share</button>';
        const button = document.createElement('button');
        button.setAttribute('aria-label', 'Download ' + title);
        button.textContent = '↓';
        button.onclick = () => {
          const a = document.createElement('a');
          a.href = '/files/' + encodeURIComponent(scheme + ' January 2026.xlsx');
          a.download = scheme + ' January 2026.xlsx';
          a.click();
        };
        out.append(button);
      }</script>""",
    # A closed section with year and month dropdowns whose rows say only Download, as navi.com does.
    "/navi": """<div class="cs-accordion-header" onclick="document.getElementById('m').style.display='block'"><span>Monthly</span></div>
      <div id="m" style="display:none"><div data-item="portfolio_portfolio-monthly">
      <select name="financial_year"><option value="">Select Financial Year</option><option>2025-2026</option><option>2026-2027</option></select>
      <select name="duration"><option value="">Select Month</option><option>September</option><option>October</option><option selected>November</option></select></div>
      <div id="out"></div></div>
      <script>document.querySelectorAll('select').forEach(s => s.addEventListener('change', () => {
        const fy = document.querySelector('[name=financial_year]').value, m = document.querySelector('[name=duration]').value;
        document.getElementById('out').innerHTML = fy === '2026-2027' && m === 'October' ? ['Flexi_Cap', 'Large_Midcap', 'ELSS_Tax_Saver_Nifty_50_Index'].map(n =>
          `<div class="document-item"><h4>Navi ${n.replaceAll('_', ' ')} Fund 1st – 31st October 2026</h4><a href="/files/Navi_${n}_Fund_1st_31st_October_2026.xlsx">Download</a></div>`).join('') : '';
      }));</script>""",
    "/html-as-file": """<a href="/fake/Monthly%20Portfolio-%20Oct%2031%202026.xlsx">Monthly Portfolio- Oct 31 2026.xlsx</a>""",
    # Every button saves under one name, as a download endpoint that names every file alike.
    "/same-name": buttons("'Portfolio.xlsx'", "mid", "largemid"),
    # Two buttons that serve the same file.
    "/same-file": buttons("id + '.xlsx'", "same", "same"),
    # Two of Navi's three files are listed; the third is not out yet.
    "/partial": """<ul>
      <li><a href="/files/Navi_Flexi_Cap_Fund_1st_31st_October_2026.xlsx">Navi Flexi Cap Fund 1st - 31st October 2026</a></li>
      <li><a href="/files/Navi_Large_Midcap_Fund_1st_31st_October_2026.xlsx">Navi Large Midcap Fund 1st - 31st October 2026</a></li></ul>""",
    # A web component with a button in its shadow root sits above the list.
    "/shadow": """<site-header></site-header>
      <script>customElements.define('site-header', class extends HTMLElement { connectedCallback() {
         const root = this.attachShadow({mode: 'open'});
         root.innerHTML = '<button id="menu">Menu</button>';
         root.getElementById('menu').addEventListener('click', () => { fetch('/clicked-menu'); }); } });</script>
      <ul><li><a href="/files/Monthly%20Portfolio-%20Oct%2031%202026.xlsx">Monthly Portfolio- Oct 31 2026.xlsx</a></li>
          <li><a href="/files/Fortnightly%20Portfolio%20-%20Oct%2031,%202026.xlsx">Fortnightly Portfolio - Oct 31, 2026.xlsx</a></li></ul>""",
    # The only match is a hidden button with no address.
    "/hidden": """<button style="display:none" aria-label="Download Monthly Portfolio- Oct 31 2026" onclick="location='/files/x.xlsx'">D</button>""",
    # Year and month dropdowns drawn by the page's script, not native selects.
    "/custom": f"""<div role="combobox" id="fy" tabindex="0">Select Financial Year</div>
      <div role="listbox" id="fy-list" style="display:none"><div role="option">FY 2025-2026</div><div role="option">FY 2026-2027</div></div>
      <div role="combobox" id="mo" tabindex="0">Select Month</div>
      <div role="listbox" id="mo-list" style="display:none"><div role="option">September</div><div role="option">October</div></div>
      <div id="out"></div>
      <script>const chosen = {{}};
      for (const id of ['fy', 'mo']) {{
        document.getElementById(id).onclick = () => document.getElementById(id + '-list').style.display = 'block';
        document.querySelectorAll(`#${{id}}-list [role=option]`).forEach(o => o.onclick = () => {{
          chosen[id] = o.textContent; document.getElementById(id).textContent = o.textContent;
          document.getElementById(id + '-list').style.display = 'none';
          document.getElementById('out').innerHTML = chosen.fy === 'FY 2026-2027' && chosen.mo === 'October' ? {NAVI_ROWS} : '';
        }});
      }}</script>""",
    # A list in pages: Mid Cap on the first, Large and Mid Cap behind Next.
    "/paged": """<div id="p1"><a href="/files/WOC%20Mid%20Cap%20Fund_Oct%202026.xlsx">WOC Mid Cap Fund_Oct 2026</a></div>
      <div id="p2" style="display:none"><a href="/files/WOC%20Large%20and%20Midcap%20Fund_Oct%202026.xlsx">WOC Large and Midcap Fund_Oct 2026</a></div>
      <button onclick="p1.style.display='none'; p2.style.display='block'; this.disabled=true">Next</button>""",
}
HITS: list[str] = []


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        HITS.append(path)
        if path in PAGES:
            self.answer(
                200,
                "text/html",
                f"<!doctype html><title>AMC</title><body>{PAGES[path]}</body>".encode(),
            )
        elif path == "/blocked":
            self.answer(
                403,
                "text/html",
                b"<title>Attention Required! | Cloudflare</title><body>Sorry, you have been blocked</body>",
            )
        elif path.startswith("/files/"):
            self.send_response(200)
            self.send_header(
                "Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{urllib.parse.quote(path.rsplit("/", 1)[-1])}"',
            )
            body = workbook(path)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path.startswith("/fake/"):
            self.send_response(200)
            self.send_header(
                "Content-Disposition", 'attachment; filename="Monthly Portfolio- Oct 31 2026.xlsx"'
            )
            self.end_headers()
            self.wfile.write(b"<!doctype html><title>Just a moment...</title>")
        else:
            self.answer(404, "text/plain", b"no")

    def answer(self, status: int, kind: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch(executable_path=CHROMIUM, headless=True)
        yield launched
        launched.close()


@pytest.fixture
def page(browser: Any) -> Iterator[Any]:
    context = browser.new_context(accept_downloads=True)
    yield context.new_page()
    context.close()


GROWW = (Want("consolidated monthly portfolio", r"monthlyportfolio", r"fortnight"),)
WHITEOAK = (
    scheme("Mid Cap", r"(?<!large)(?<!and)midcap"),
    scheme("Large and Mid Cap", r"large(and)?midcap"),
)
NAVI = (
    Want("Flexi Cap", r"naviflexicap"),
    Want("Large & Midcap", r"navilarge(and)?midcap"),
    Want("ELSS", r"navielsstaxsavernifty50index"),
)


def test_a_link_that_opens_a_tab_is_downloaded_and_named_by_the_site(
    base: str, page: Any, tmp_path: Path
) -> None:
    result = visit(page, Amc("groww", f"{base}/groww", GROWW), "2026-10", tmp_path, check=False)
    assert (result.status, result.files) == (
        Status.DOWNLOADED,
        ["Monthly Portfolio- Oct 31 2026.xlsx"],
    )
    assert [path.name for path in tmp_path.iterdir()] == ["Monthly Portfolio- Oct 31 2026.xlsx"]


def test_edelweiss_opens_the_monthly_portfolio_tab(base: str, page: Any, tmp_path: Path) -> None:
    amc = next(amc for amc in AMCS if amc.slug == "edelweiss")
    fixture = replace(amc, page=f"{base}/edelweiss-monthly")
    result = visit(page, fixture, "2026-01", tmp_path, check=False)
    assert result.status is Status.DOWNLOADED
    assert result.files == ["EDEL_Portfolio Monthly Notes 31-Jan-2026.xlsx"]


def test_bajaj_keeps_the_monthly_accordion_open_to_download(
    base: str, page: Any, tmp_path: Path
) -> None:
    amc = next(amc for amc in AMCS if amc.slug == "bajaj-finserv")
    fixture = replace(amc, page=f"{base}/bajaj-monthly")
    result = visit(page, fixture, "2026-01", tmp_path, check=False)
    assert result.status is Status.DOWNLOADED
    assert result.files == ["bajaj_finserv_mutual_fund_monthly_portfolio_as_on_31_jan_2026.xlsx"]


def test_buttons_behind_a_tab_save_each_scheme(base: str, page: Any, tmp_path: Path) -> None:
    result = visit(
        page,
        Amc("whiteoak-capital", f"{base}/whiteoak", WHITEOAK, whiteoak, filtered=True),
        "2026-10",
        tmp_path,
        check=False,
    )
    assert result.status is Status.DOWNLOADED
    assert sorted(result.files) == [
        "WOC Large and Midcap Fund_Oct 2026.xlsx",
        "WOC Mid Cap Fund_Oct 2026.xlsx",
    ]


def test_whiteoak_downloads_january_via_the_named_scheme_tabs(
    base: str, page: Any, tmp_path: Path
) -> None:
    amc = next(amc for amc in AMCS if amc.slug == "whiteoak-capital")
    fixture = replace(amc, page=f"{base}/whiteoak-schemes", wants=WHITEOAK)
    result = visit(page, fixture, "2026-01", tmp_path, check=False)
    assert result.status is Status.DOWNLOADED
    assert sorted(result.files) == [
        "Large & Mid Cap January 2026.xlsx",
        "Mid Cap January 2026.xlsx",
    ]


def test_the_year_and_month_are_chosen_and_rows_read_by_their_title(
    base: str, page: Any, tmp_path: Path
) -> None:
    result = visit(
        page,
        Amc("navi", f"{base}/navi", NAVI, navi, filtered=True),
        "2026-10",
        tmp_path,
        check=False,
    )
    assert result.status is Status.DOWNLOADED
    assert len(result.files) == 3


def test_check_mode_downloads_nothing(base: str, page: Any, tmp_path: Path) -> None:
    result = visit(
        page,
        Amc("navi", f"{base}/navi", NAVI, navi, filtered=True),
        "2026-10",
        tmp_path,
        check=True,
    )
    assert result.status is Status.WOULD_DOWNLOAD and len(result.files) == 3
    assert not any(tmp_path.iterdir())


def test_a_month_not_listed_is_incomplete_and_says_what_the_page_showed(
    base: str, page: Any, tmp_path: Path
) -> None:
    result = visit(page, Amc("groww", f"{base}/groww", GROWW), "2026-11", tmp_path, check=False)
    assert result.status is Status.INCOMPLETE and result.missing == [
        "consolidated monthly portfolio"
    ]
    assert any("Monthly Portfolio- Oct 31 2026" in line for line in result.seen)


def test_a_challenge_page_is_left_alone(base: str, page: Any, tmp_path: Path) -> None:
    result = visit(page, Amc("groww", f"{base}/blocked", GROWW), "2026-10", tmp_path, check=False)
    assert (result.status, result.detail) == (Status.BLOCKED, "Cloudflare challenge")


def test_a_page_saved_as_xlsx_is_refused(base: str, page: Any, tmp_path: Path) -> None:
    result = visit(
        page, Amc("groww", f"{base}/html-as-file", GROWW), "2026-10", tmp_path, check=False
    )
    assert result.status is Status.BAD_FILE


def files_fetched() -> list[str]:
    return [path for path in HITS if path.startswith("/files/")]


def test_two_files_the_site_names_alike_are_both_kept(base: str, page: Any, tmp_path: Path) -> None:
    result = visit(
        page,
        Amc("whiteoak-capital", f"{base}/same-name", WHITEOAK, whiteoak, filtered=True),
        "2026-10",
        tmp_path,
        check=False,
    )
    assert result.status is Status.DOWNLOADED
    assert len(set(result.files)) == 2
    assert len({path.read_bytes() for path in tmp_path.iterdir()}) == 2


def test_two_buttons_that_give_the_same_file_are_not_stored(
    base: str, page: Any, tmp_path: Path
) -> None:
    result = visit(
        page,
        Amc("whiteoak-capital", f"{base}/same-file", WHITEOAK, whiteoak, filtered=True),
        "2026-10",
        tmp_path,
        check=False,
    )
    assert result.status is Status.SAME_FILE


def test_nothing_is_downloaded_until_every_file_is_listed(
    base: str, page: Any, tmp_path: Path
) -> None:
    HITS.clear()
    result = visit(page, Amc("navi", f"{base}/partial", NAVI), "2026-10", tmp_path, check=False)
    assert (result.status, result.missing) == (Status.INCOMPLETE, ["ELSS"])
    assert files_fetched() == []
    assert not any(tmp_path.iterdir())


def test_a_button_in_a_shadow_root_does_not_shift_the_click(
    base: str, page: Any, tmp_path: Path
) -> None:
    HITS.clear()
    result = visit(page, Amc("groww", f"{base}/shadow", GROWW), "2026-10", tmp_path, check=False)
    assert (result.status, result.files) == (
        Status.DOWNLOADED,
        ["Monthly Portfolio- Oct 31 2026.xlsx"],
    )
    assert "/clicked-menu" not in HITS


def test_a_hidden_button_with_no_address_is_not_a_file(
    base: str, page: Any, tmp_path: Path
) -> None:
    result = visit(page, Amc("groww", f"{base}/hidden", GROWW), "2026-10", tmp_path, check=False)
    assert result.status is Status.INCOMPLETE


def test_dropdowns_drawn_by_the_page_are_chosen_like_native_ones(
    base: str, page: Any, tmp_path: Path
) -> None:
    result = visit(
        page, Amc("navi", f"{base}/custom", NAVI, filtered=True), "2026-10", tmp_path, check=False
    )
    assert result.status is Status.DOWNLOADED
    assert len(result.files) == 3


def test_files_on_different_pages_of_a_list_are_each_downloaded_once(
    base: str, page: Any, tmp_path: Path
) -> None:
    HITS.clear()
    result = visit(
        page, Amc("whiteoak-capital", f"{base}/paged", WHITEOAK), "2026-10", tmp_path, check=False
    )
    assert result.status is Status.DOWNLOADED
    assert sorted(files_fetched()) == [
        "/files/WOC Large and Midcap Fund_Oct 2026.xlsx",
        "/files/WOC Mid Cap Fund_Oct 2026.xlsx",
    ]


def test_a_check_records_no_visit_and_the_morning_run_stores_the_month(
    base: str, browser: Any, vps: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(amc_fetch, "STAGING", tmp_path / "staging")
    spike = vps / amc_fetch.REPO / "spikes/mf-consensus"
    spike.mkdir(parents=True)
    (vps / STORE / "raw").mkdir(parents=True)
    (spike / "run_month.sh").write_text('#!/bin/sh\necho "no build of 2026-10 has run yet"\n')
    (spike / "run_month.sh").chmod(0o755)
    logs = tmp_path / "logs"
    logs.mkdir()

    @contextlib.contextmanager
    def browse() -> Iterator[Any]:
        context = browser.new_context(accept_downloads=True)
        try:
            yield context
        finally:
            context.close()

    groww = Amc("groww", f"{base}/groww", GROWW)
    morning = datetime.datetime(2026, 11, 9, 8, 30)
    assert run([groww], "2026-10", logs, check=True, now=morning, browse=browse) == 0
    assert not (logs / "visits.json").exists()

    assert run([groww], "2026-10", logs, scheduled=True, now=morning, browse=browse) == 0
    assert [path.name for path in (vps / STORE / "raw/groww/2026-10").iterdir()] == [
        "Monthly Portfolio- Oct 31 2026.xlsx"
    ]
    assert json.loads((logs / "visits.json").read_text()) == {"2026-10 groww": "2026-11-09"}
    assert "no build of 2026-10 has run yet" in (logs / "2026-11-09-2026-10.txt").read_text()
