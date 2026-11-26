"""Run with: uv run --with pytest pytest test_amc_fetch.py"""

import datetime
import io
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import amc_fetch
import pytest
from amc_fetch import (
    AMCS,
    REPO,
    STORE,
    Link,
    Status,
    Visit,
    challenge,
    file_name,
    last_month,
    match,
    names_month,
    notice,
    rebuild,
    run,
    safe_name,
    spreadsheet_suffix,
    states_month_end,
    to_visit,
    upload,
    vps_presence,
    wants_for,
    year_forms,
)

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "links.json").read_text())
BY_SLUG = {amc.slug: amc for amc in AMCS}


def test_whiteoak_requires_only_schemes_that_had_launched_by_month_end() -> None:
    amc = BY_SLUG["whiteoak-capital"]
    january = {want.name for want in wants_for(amc, "2026-01")}
    february = {want.name for want in wants_for(amc, "2026-02")}
    august = {want.name for want in wants_for(amc, "2026-08")}
    assert february - january == {"Consumption Opportunities"}
    assert august - february == {"Dividend Yield"}
    assert len(august) == 14


def test_navi_matches_both_elss_statements_in_march() -> None:
    amc = BY_SLUG["navi"]
    disclosures = [
        Link("Navi ELSS Tax Saver Fund 1st to 31st March 2026", ""),
        Link("Navi ELSS Tax Saver Nifty 50 Index Fund 1st to 31st March 2026", ""),
    ]
    assert match(wants_for(amc, "2026-03"), disclosures, "2026-03") == {
        "ELSS Tax Saver": disclosures[0],
        "ELSS Tax Saver Nifty 50 Index": disclosures[1],
    }
    assert "ELSS Tax Saver" not in {want.name for want in wants_for(amc, "2026-04")}


def test_backfill_checks_the_workbook_date_even_when_the_filename_looks_right(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Monthly Equity Portfolio Feb 2026.xlsx"
    book = pytest.importorskip("openpyxl").Workbook()
    book.active.append(["Monthly Portfolio Statement as on 28th February, 2026"])
    book.save(path)
    assert states_month_end(path, "2026-02")
    assert not states_month_end(path, "2026-01")


def test_a_historical_cli_run_defers_the_rebuild(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(amc_fetch, "LOGS", tmp_path)
    monkeypatch.setattr(sys, "argv", ["amc_fetch.py", "--month", "2026-01"])

    def run_backfill(_amcs, month, _logs, *, store_only, **_options):
        assert month == "2026-01"
        assert store_only
        return 0

    monkeypatch.setattr(amc_fetch, "run", run_backfill)
    assert amc_fetch.main() == 0


WHITEOAK_OCTOBER = [
    "WOC Banking and Financial Services Fund_Oct 2026",
    "WOC Consumption Opportunities Fund_Oct 2026",
    "WOC Digital Bharat Fund_Oct 2026",
    "WOC Dividend Yield Fund_Oct 2026",
    "WOC ELSS Tax Saver Fund_Oct 2026",
    "WOC ESG BIC Fund_Oct 2026",
    "WOC Flexicap Fund_Oct 2026",
    "WOC Large and Midcap Fund_Oct 2026",
    "WOC Largecap Fund_Oct 2026",
    "WOC Mid Cap Fund_Oct 2026",
    "WOC Multi Cap Fund_Oct 2026",
    "WOC Pharma and Healthcare Fund_Oct 2026",
    "WOC Quality Equity Fund_Oct 2026",
    "WOC Special Opportunities Fund_Oct 2026",
]
WHITEOAK_SEPTEMBER = [
    name.replace("_Oct", "_Sept").replace("Dividend Yield", "Dividend Yeild")
    for name in WHITEOAK_OCTOBER
]


def links(slug: str) -> list[Link]:
    return [Link(text, href) for text, href in FIXTURES[slug]["links"]]


def taken(slug: str, month: str) -> set[str]:
    """What the matcher picks for the month, by the file name in its address, or its label when it has none."""
    return {
        file_name(link.href) or link.text.removeprefix("Download ")
        for link in match(wants_for(BY_SLUG[slug], month), links(slug), month).values()
    }


def test_every_amc_has_archived_links() -> None:
    assert set(FIXTURES) == set(BY_SLUG)
    assert len(AMCS) == 7


@pytest.mark.parametrize(
    ("slug", "month", "files"),
    [
        ("kotak-mahindra", "2026-09", {"Kotak-ConsolidatedSEBIPortfolioSeptember2026.xlsx"}),
        ("kotak-mahindra", "2026-10", {"Kotak-ConsolidatedSEBIPortfolioOctober2026.xlsx"}),
        ("lic", "2026-07", {"LIC MF Monthly Equity Portfolio_Jul-26.xlsx"}),
        ("lic", "2026-09", {"LIC MF Monthly Equity Portfolio_Sep_26.xlsx"}),
        ("lic", "2026-10", {"LIC MF Monthly Equity Portfolio_Oct-26.xlsx"}),
        ("whiteoak-capital", "2026-09", set(WHITEOAK_SEPTEMBER)),
        # The archive's own address for one October file is preferred to a label with no address.
        (
            "whiteoak-capital",
            "2026-10",
            set(WHITEOAK_OCTOBER) - {"WOC Dividend Yield Fund_Oct 2026"}
            | {"WOC_Dividend_Yield_Fund_Oct_2026_0e1a68eefa.xlsx"},
        ),
        (
            "edelweiss",
            "2025-12",
            {"EDEL_Portfolio Monthly Notes 31-Dec-2025_09012026_050035_PM.xlsx"},
        ),
        ("edelweiss", "2026-07", {"EDEL_Portfolio_Monthly_Notes_31Jul2026_10082026130139.xlsx"}),
        ("edelweiss", "2026-09", {"EDEL_Portfolio_Monthly_Notes_30Sep2026_09102026151145.xlsx"}),
        ("edelweiss", "2026-10", {"EDEL_Portfolio_Monthly_Notes_31Oct2026_09112026141159.xlsx"}),
        (
            "bajaj-finserv",
            "2026-08",
            {"Bajaj-Finserv-Mutual-Fund_Monthly-Portfolio-as-on-31-Aug-2026.xls"},
        ),
        (
            "bajaj-finserv",
            "2026-09",
            {"Bajaj-Finserv-Mutual-Fund_Monthly-Portfolio-as-on-30-Sep2026-1.xls"},
        ),
        (
            "bajaj-finserv",
            "2026-10",
            {"Bajaj-Finserv-Mutual-Fund_Monthly-Portfolio-as-on-31-Oct-2026.xls"},
        ),
        ("groww", "2026-05", {"Monthly Portfolio- May 31, 2026.xlsx"}),
        ("groww", "2026-07", {"Monthly Portfolio- July 31 2026.xlsx"}),
        ("groww", "2026-09", {"Groww-Monthly-Portfolio--Sep-30-2026.xlsx"}),
        ("groww", "2026-10", {"Groww-Monthly-Portfolio--Oct-31-2026.xlsx"}),
        (
            "navi",
            "2026-09",
            {
                "Navi_ELSS_Tax_Saver_Nifty_50_Index_Fund_1st_30th_September_2026_20261009174223.xlsx",
                "Navi_Flexi_Cap_Fund_1st_30th_September_2026_20261009174229.xlsx",
                "Navi_Large_Midcap_Fund_1st_30th_September_2026_20261009174228.xlsx",
            },
        ),
        (
            "navi",
            "2026-10",
            {
                "Navi_ELSS_Tax_Saver_Nifty_50_Index_Fund_1st_31st_October_2026_20261109191526.xlsx",
                "Navi_Flexi_Cap_Fund_1st_31st_October_2026_20261109191526.xlsx",
                "Navi_Large_Midcap_Fund_1st_31st_October_2026_20261109191527.xlsx",
            },
        ),
    ],
)
def test_each_amc_takes_only_its_equity_files_for_the_month(
    slug: str, month: str, files: set[str]
) -> None:
    assert taken(slug, month) == files
    wants = wants_for(BY_SLUG[slug], month)
    assert len(match(wants, links(slug), month)) == len(wants)


@pytest.mark.parametrize(
    ("slug", "month"),
    [
        ("groww", "2026-08"),  # only "Fortnightly Portfolio - Aug 15, 2026" is listed
        ("edelweiss", "2026-05"),  # only the SIF strategy's monthly notes
        ("lic", "2026-06"),
        ("kotak-mahindra", "2026-11"),
        ("navi", "2026-11"),
    ],
)
def test_a_month_not_yet_listed_takes_nothing(slug: str, month: str) -> None:
    assert match(BY_SLUG[slug].wants, links(slug), month) == {}


def test_a_month_partly_listed_leaves_the_rest_missing() -> None:
    only_flexi = [link for link in links("navi") if "Flexi_Cap" in link.href]
    assert set(match(BY_SLUG["navi"].wants, only_flexi, "2026-10")) == {"Flexi Cap"}


def test_an_xlsx_is_preferred_to_an_xls_and_a_pdf_is_never_taken() -> None:
    wants = BY_SLUG["groww"].wants
    both = [
        Link("Monthly Portfolio- Aug 31, 2025.xls", "https://x/a.xls"),
        Link("Monthly Portfolio- Aug 31, 2025.xlsx", "https://x/a.xlsx"),
    ]
    assert (
        match(wants, both, "2025-08")["consolidated monthly portfolio"].href == "https://x/a.xlsx"
    )
    assert match(wants, [Link("Monthly Portfolio Aug 31 2025", "https://x/a.pdf")], "2025-08") == {}


def test_a_generic_download_button_is_read_with_its_row() -> None:
    row = Link("Download Navi Flexi Cap Fund 1st – 31st October 2026", "")
    assert set(match(BY_SLUG["navi"].wants, [row], "2026-10")) == {"Flexi Cap"}


@pytest.mark.parametrize(
    ("text", "month", "names"),
    [
        ("Monthly Portfolio- Oct 31 2026.xlsx", "2026-10", True),
        ("EDEL_Portfolio_Monthly_Notes_31Oct2026_09112026141159.xlsx", "2026-10", True),
        ("ConsolidatedSEBIPortfolioOctober2026.xlsx", "2026-10", True),
        ("LIC MF Monthly Equity Portfolio_Sep_26.xlsx", "2026-09", True),
        ("WOC Dividend Yeild Fund_Sept 2026.xlsx", "2026-09", True),
        ("Navi_Flexi_Cap_Fund_1st_31st_October_2026_20261109191526.xlsx", "2026-10", True),
        ("Fortnightly Portfolio - Aug 15, 2026.xlsx", "2026-08", False),
        ("Fortnightly Portfolio 15 Oct 26.xlsx", "2026-10", False),
        ("Monthly Portfolio 31 Oct 26.xlsx", "2026-10", True),
        ("Monthly Portfolio- Oct 31 2026.xlsx", "2026-11", False),
        ("Monthly Portfolio- Oct 31 2025.xlsx", "2026-10", False),
        ("Bajaj-Finserv-2026-10.xlsx", "2026-10", False),
    ],
)
def test_a_link_names_the_month_end(text: str, month: str, names: bool) -> None:
    assert names_month(text, month) is names


def xlsx() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return buffer.getvalue()


def test_only_a_whole_workbook_counts_as_a_spreadsheet() -> None:
    assert spreadsheet_suffix(xlsx()) == ".xlsx"
    assert spreadsheet_suffix(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504)) == ".xls"
    assert (
        spreadsheet_suffix(b"<!DOCTYPE html><title>Attention Required! | Cloudflare</title>")
        is None
    )
    assert spreadsheet_suffix(xlsx()[:-40]) is None
    plain = io.BytesIO()
    with zipfile.ZipFile(plain, "w") as archive:
        archive.writestr("notes.txt", "not a workbook")
    assert spreadsheet_suffix(plain.getvalue()) is None


# Shortened from the page this server got from mf.whiteoakamc.com on 21 Nov 2026.
CLOUDFRONT = "403 ERROR\nThe request could not be satisfied.\nRequest blocked. We can't connect to the server for this app or website at this time."


@pytest.mark.parametrize(
    ("url", "status", "title", "text", "found"),
    [
        (
            "https://mf.whiteoakamc.com/regulatory-disclosures/scheme-portfolios",
            403,
            "ERROR: The request could not be satisfied",
            CLOUDFRONT,
            "CloudFront block",
        ),
        (
            "https://growwmf.in/statutory-disclosure/portfolio",
            403,
            "Attention Required! | Cloudflare",
            "Sorry, you have been blocked",
            "Cloudflare challenge",
        ),
        (
            "https://www.edelweissmf.com/statutory",
            403,
            "Access Denied",
            "Access Denied\nYou don't have permission to access this server.\nReference #18.6f2c1402.1732180000.1a2b3c4d",
            "Akamai block",
        ),
        (
            "https://validate.perfdrive.com/?ssa=1",
            200,
            "Radware Captcha Page",
            "Please solve this CAPTCHA",
            "Radware bot check",
        ),
        ("https://www.licmf.com/downloads/monthly-portfolio", 502, "Bad Gateway", "", "HTTP 502"),
        (
            "https://www.licmf.com/downloads/monthly-portfolio",
            200,
            "Monthly Portfolio | LIC Mutual Fund",
            "Monthly Portfolio Fortnightly Portfolio\n" * 40
            + "This site is protected by reCAPTCHA and the Google Privacy Policy and Terms of Service apply.",
            None,
        ),
        (
            "https://www.kotakmf.com/Information/forms-and-downloads",
            200,
            "Kotak Mutual Fund",
            "Please complete the security check. Enter the characters shown in the CAPTCHA.",
            "captcha",
        ),
        (
            "https://www.kotakmf.com/Information/forms-and-downloads",
            200,
            "hCaptcha challenge",
            "",
            "captcha",
        ),
        (
            "https://www.licmf.com/downloads/monthly-portfolio",
            200,
            "Monthly Portfolio | LIC Mutual Fund",
            "Monthly Portfolio Fortnightly Portfolio Consolidated Portfolio",
            None,
        ),
    ],
)
def test_a_challenge_or_an_error_page_is_recognised(
    url: str, status: int, title: str, text: str, found: str | None
) -> None:
    assert challenge(url, status, title, text) == found


def test_the_month_is_the_one_just_ended() -> None:
    assert last_month(datetime.date(2026, 12, 9)) == "2026-11"
    assert last_month(datetime.date(2027, 1, 8)) == "2026-12"


def test_a_year_dropdown_may_write_the_financial_year() -> None:
    assert {"2026", "20262027", "202627"} <= year_forms("2026-10")
    assert {"2027", "20262027"} <= year_forms("2027-03")
    assert {"fy20262027", "fy2627", "2627"} <= year_forms("2026-10")


def test_the_vps_says_which_amcs_it_holds(vps: Path) -> None:
    store = vps / STORE
    (store / "raw/groww/2026-11").mkdir(parents=True)
    (store / "raw/groww/2026-11/Monthly Portfolio- Nov 30 2026.xlsx").write_bytes(b"x")
    (store / "raw/lic/2026-11").mkdir(parents=True)
    assert vps_presence(["groww", "lic", "navi"], "2026-11") == {"groww"}


def test_a_page_is_opened_only_for_an_amc_missing_and_not_opened_today_for_the_month() -> None:
    today = datetime.date(2026, 12, 9)
    visited = {
        "2026-11 lic": "2026-12-09",
        "2026-11 navi": "2026-12-08",
        "2026-10 bajaj-finserv": "2026-12-09",
    }
    todo, skipped = to_visit(AMCS, {"groww"}, visited, today, "2026-11")
    opened = [amc.slug for amc in todo]
    assert "groww" not in opened and "lic" not in opened
    assert "navi" in opened and "bajaj-finserv" in opened
    assert {(visit.slug, visit.status) for visit in skipped} == {
        ("groww", Status.PRESENT),
        ("lic", Status.VISITED_TODAY),
    }


@pytest.mark.parametrize(
    ("suggested", "fallback", "name"),
    [
        ("Monthly Portfolio- Oct 31 2026.xlsx", "x", "Monthly Portfolio- Oct 31 2026.xlsx"),
        ("../../etc/WOC Mid Cap.xlsx", "x", "WOC Mid Cap.xlsx"),
        ("", "Download WOC Mid Cap Fund_Oct 2026", "Download WOC Mid Cap Fund_Oct 2026"),
        (".", "Navi Flexi Cap", "Navi Flexi Cap"),
        ("..", "Navi Flexi Cap", "Navi Flexi Cap"),
        (".xlsx", "Navi Flexi Cap", "xlsx"),
        ("", "", "download"),
        ("", "Download / ? *", "Download"),
    ],
)
def test_a_download_is_saved_under_a_plain_file_name(
    suggested: str, fallback: str, name: str
) -> None:
    assert safe_name(suggested, fallback) == name


def test_the_notification_names_what_was_stored_what_is_not_listed_and_what_failed() -> None:
    results = [
        Visit("groww", Status.STORED),
        Visit("navi", Status.INCOMPLETE, missing=["ELSS"]),
        Visit("lic", Status.BLOCKED, "Cloudflare challenge"),
        Visit("kotak-mahindra", Status.PRESENT),
    ]
    text = notice("2026-11", results, "")
    assert text is not None
    assert "stored groww" in text and "not listed yet: navi" in text and "could not get lic" in text
    assert "kotak" not in text
    assert notice("2026-11", [Visit("navi", Status.INCOMPLETE)], "") is not None
    assert notice("2026-11", [Visit("lic", Status.BLOCKED)], "") is not None
    assert (
        notice("2026-11", [Visit("groww", Status.PRESENT), Visit("lic", Status.VISITED_TODAY)], "")
        is None
    )


def test_a_scheduled_run_woken_outside_the_morning_opens_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(amc_fetch, "SSH", ("false",))

    def browse() -> None:
        raise AssertionError("the browser was opened")

    afternoon = datetime.datetime(2026, 12, 9, 14, 5)
    assert run(list(AMCS), "2026-11", tmp_path, scheduled=True, now=afternoon, browse=browse) == 0
    assert not (tmp_path / "visits.json").exists()
    assert "outside" in (tmp_path / "2026-12-09-2026-11.txt").read_text()


def test_files_land_in_the_month_folder_in_one_move_and_never_overwrite(
    vps: Path, tmp_path: Path
) -> None:
    local = tmp_path / "local"
    local.mkdir()
    for name in ("Navi Flexi Cap.xlsx", "Navi Large Midcap.xlsx"):
        (local / name).write_bytes(b"first")
    assert upload("navi", "2026-11", sorted(local.iterdir())) == "stored"
    folder = vps / STORE / "raw/navi/2026-11"
    assert sorted(path.name for path in folder.iterdir()) == [
        "Navi Flexi Cap.xlsx",
        "Navi Large Midcap.xlsx",
    ]
    (local / "Navi Flexi Cap.xlsx").write_bytes(b"second")
    assert upload("navi", "2026-11", [local / "Navi Flexi Cap.xlsx"]) == "present"
    assert (folder / "Navi Flexi Cap.xlsx").read_bytes() == b"first"
    assert not any((vps / STORE / "incoming").iterdir())


def test_a_folder_filled_while_the_files_were_on_their_way_is_left_alone(
    vps: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another copy lands in the month folder just before this one's move, so the move must not nest
    this copy inside it."""
    folder = vps / STORE / "raw/navi/2026-11"
    shims = tmp_path / "shims"
    shims.mkdir()
    real_mv = shutil.which("mv")
    (shims / "mv").write_text(
        f'#!/bin/sh\nmkdir -p "{folder}" && echo other > "{folder}/Other.xlsx"\nexec {real_mv} "$@"\n'
    )
    (shims / "mv").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shims}:{os.environ['PATH']}")
    local = tmp_path / "local"
    local.mkdir()
    (local / "Navi Flexi Cap.xlsx").write_bytes(b"mine")
    assert upload("navi", "2026-11", [local / "Navi Flexi Cap.xlsx"]) == "present"
    assert sorted(path.name for path in folder.iterdir()) == ["Other.xlsx"]
    assert not any((vps / STORE / "incoming").iterdir())


def test_the_vps_decides_whether_late_files_need_a_rebuild(vps: Path) -> None:
    spike = vps / REPO / "spikes/mf-consensus"
    spike.mkdir(parents=True)
    (spike / "run_month.sh").write_text('#!/bin/sh\necho "run_month $*"\n')
    (spike / "run_month.sh").chmod(0o755)
    assert rebuild("2026-11") == (
        True,
        "run_month --if-late ../../.data/mf-consensus 2026-11 2026-10",
    )
