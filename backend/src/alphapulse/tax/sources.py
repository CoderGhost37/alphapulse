"""The official pages the seeded tax rules cite, with each passage copied verbatim.

Read by hand on 20 Nov 2026. The app never fetches them. The Income Tax Department's own
capital-gains page answered 403 to the VPS that day, so the spec's reading of it on 13 Nov 2026
is cited as that, and the department's rules are confirmed from the Ministry of Finance's
releases, AMFI's note and the Finance Bill 2026 memorandum instead.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    url: str
    # Verbatim from the page. Text inside square brackets is ours.
    passage: str


CBDT_FAQ = "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2036604"
BUDGET_2024 = "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2035596"
AMFI_NOTE = (
    "https://www.amfiindia.com/investor/knowledge-center-info?zoneName=TaxRegimeForMutualFunds"
)
MEMO_2026 = "https://www.indiabudget.gov.in/doc/memo.pdf"
ACT_2025 = "https://www.pib.gov.in/PressNoteDetails.aspx?ModuleId=3&NoteId=155137&lang=2&reg=3"
ITD_CAPITAL_GAIN = "https://www.incometaxindia.gov.in/w/capital-gain"

FAQ_IN_FORCE = Source(
    CBDT_FAQ,
    "[CBDT FAQs, 24 Jul 2024, Q2] The new provisions for taxation of capital gains come into "
    "force from 23.7.2024 and shall apply to any transfer made on or after 23.7.2024.",
)
FAQ_HOLDING = Source(
    CBDT_FAQ,
    "[Q3] There are only two holding periods,- for listed securities, it is one year, for all "
    "other assets, it is two years.",
)
FAQ_EQUITY_RATES = Source(
    CBDT_FAQ,
    "[Q6] Rate for short-term STT paid listed equity, Equity oriented mutual fund and units of "
    "business trust (Section 111A) has increased from 15 to 20%. Similarly the rate for these "
    "assets for long-term (S. 112A) has increased from 10 to 12.5%.",
)
FAQ_EXEMPTION = Source(
    CBDT_FAQ,
    "[Q7] The exemption limit of 1 lakh for LTCG on these assets has also increased to 1.25 "
    "lakh Rs. This increased exemption limit will apply for FY 2024-25 and subsequent years.",
)
FAQ_OTHER_LTCG = Source(
    CBDT_FAQ,
    "[Q8] The rate for other long-term capital gains on all assets has been rationalized to "
    "12.5% without indexation (Section 112). This rate was earlier 20% with indexation.",
)
BUDGET_DEBT_FUNDS = Source(
    BUDGET_2024,
    "Finance Minister added that the unlisted bonds and debentures, debt mutual funds and market "
    "linked debentures, irrespective of holding period, will attract tax on capital gains at "
    "applicable rates.",
)
AMFI_EQUITY_HOLDING = Source(
    AMFI_NOTE,
    "Capital gains arising on the transfer or redemption of equity-oriented units held for a "
    "period of more than 12 months, immediately preceding the date of transfer, should be "
    "regarded as 'long-term capital gains'.",
)
AMFI_111A = Source(
    AMFI_NOTE,
    "As per section 111A of the Income-tax Act, 1961 (the Act) short-term capital gains on "
    "transfer of units before 23 July 2024 of EOFs shall be taxable @15% and for transfer on or "
    "after 23 July 2024 shall be taxable @20%.",
)
AMFI_112A = Source(
    AMFI_NOTE,
    "As per section 112A of the Act, long-term capital gains, exceeding ₹ 1,25,000, on transfer "
    "of units of EOFs before 23 July 2024 shall be taxable at the rate of 10% and on transfer of "
    "units on or after 23 July 2024 shall be taxable at the rate of 12.5% provided transfer of "
    "such units is subject to STT",
)
AMFI_50AA = Source(
    AMFI_NOTE,
    "Finance Act 2023 has introduced section 50AA which provides that any gains on transfer / "
    "redemption of units of specified mutual funds acquired on or after 1 April 2023 are deemed "
    "as short-term capital gains.",
)
AMFI_SPECIFIED_TABLE = Source(
    AMFI_NOTE,
    "[Table image taxregime_1, SPECIFIED MUTUAL FUND, Resident Individual / HUF / AOP / BOI:] "
    "Short Term: At the applicable Tax slab rate. Long Term: NA",
)
AMFI_NEW_DEFINITION = Source(
    AMFI_NOTE,
    "Accordingly, as per the amended definition, which is applicable from FY 2025-26, only debt "
    "oriented mutual fund schemes (including fund of fund) should be covered within the ambit of "
    "section 50AA of the Act.",
)
AMFI_OLD_DEFINITION = Source(
    AMFI_NOTE,
    "For the purposes of section 50AA, “specified mutual fund” means a mutual fund by whatever "
    "name called, where not more than 35% of its total proceeds is invested in the equity shares "
    "of domestic companies.",
)
AMFI_OTHER_HOLDING = Source(
    AMFI_NOTE,
    "Capital gains arising on transfer or redemption of Units of schemes other than EOF and other "
    "than specified mutual fund as per section 50AA of the Act shall be regarded as long-term "
    "capital gains, if such units are held for a period of more than 12 months (in case of listed "
    "units)/24 months (in case of unlisted units) immediately preceding the date of such transfer "
    "(i.e. on or after 23 July 2024). If the transfer take place before 23 July 2024, then capital "
    "gains arising on transfer or redemption of such units shall be regarded as long-term capital "
    "gains, if such units are held for a period of more than 36 months.",
)
AMFI_112 = Source(
    AMFI_NOTE,
    "As per section 112 of the Act, any income arising from the transfer of long-term capital "
    "asset, which is chargeable under head capital gains shall be taxable at 20% with indexation "
    "benefit if the transfer takes place before 23 July 2024 and at 12.5% without indexation "
    "benefit if transfer take place on or after 23 July 2024.",
)
AMFI_OTHER_TABLE = Source(
    AMFI_NOTE,
    "[Table image taxregime_2, OTHER MUTUAL FUNDS, Resident Individual:] Short Term: At the "
    "applicable Tax slab rate. Long Term: 20%/12.5%",
)
AMFI_GOLD_SPECIFIED = Source(
    AMFI_NOTE,
    'Various Categories of MF Schemes which fall under "Specified Mutual Funds" for FY 2024-25 '
    "[...] Gold ETFs / Bond ETF / Liquid ETF",
)
MEMO_NO_RATE_CHANGE = Source(
    MEMO_2026,
    "[Finance Bill 2026 memorandum, as introduced] In respect of income of all categories of "
    "assessees liable to tax for the tax year 2026-27, the rates of income-tax have either been "
    "specified in specific sections of the Act [...] or have been specified in Part I-B of the "
    "First Schedule to the Bill. There is no change proposed in tax rates either in these "
    "specific sections or in the First Schedule.",
)
MEMO_SECTIONS = Source(
    MEMO_2026,
    "[For the assessment year 2026-27:] capital gains under the provisions of section 111A, "
    "section 112 and section 112A of the Income-tax Act, 1961 [and for the tax year 2026-27:] "
    "capital gains under the provisions of sections 196, 197 and 198 of the Act",
)
ACT_IN_FORCE = Source(
    ACT_2025,
    "Income Tax Act, 2025 to be effective from April 1, 2026. [...] No modifications of tax "
    "rates, preserving predictability for taxpayers.",
)
SPEC_ITD_EQUITY = Source(
    ITD_CAPITAL_GAIN,
    "[Not re-read: the page answered 403 on 20 Nov 2026. The spec's reading of 13 Nov 2026, "
    "docs/spec-scout.tsx section 5, row: listed equity shares, equity-oriented mutual funds, "
    "units of business trusts, with STT paid as required:] More than 12 months [...] STCG "
    "(section 111A on the ITD page): 20% if transferred on "
    "or after 23 July 2024 (15% if transferred before that date). LTCG (section 112A): 12.5% on "
    "gains above ₹1,25,000 in a year if transferred on or after 23 July 2024 (10% if "
    "transferred before).",
)
SPEC_ITD_SPECIFIED = Source(
    ITD_CAPITAL_GAIN,
    "[Not re-read: the page answered 403 on 20 Nov 2026. The spec's reading of 13 Nov 2026:] "
    "Taxed at the investor’s slab rate, regardless of holding period (ITD/AMFI/section 50AA "  # noqa: RUF001
    "framework [...]). No indexation.",
)
