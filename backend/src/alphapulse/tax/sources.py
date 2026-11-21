"""The official pages the seeded tax rules cite, with each passage copied verbatim.

Read by hand on 20 Nov 2026, and the Acts, the 2024 memorandum, SEBI's master circulars and the
Securities Contracts (Regulation) Act on 21 Nov 2026. The app never fetches them. The Income
Tax Department's own site answered 403 to the VPS both days, so the spec's reading of its
capital-gains page on 13 Nov 2026 is cited as that, and the rules rest on the Acts as published
in the Gazette of India, the Ministry of Finance's releases, AMFI's note and SEBI instead.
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
# The Finance (No. 2) Act, 2024 (15 of 2024) and the Income-tax Act, 2025 (30 of 2025) as
# published in the Gazette of India.
FINANCE_ACT_2024 = "https://egazette.gov.in/WriteReadData/2024/256436.pdf"
INCOME_TAX_ACT_2025 = "https://egazette.gov.in/WriteReadData/2025/265620.pdf"
MEMO_2024 = "https://www.indiabudget.gov.in/budget2024-25/doc/memo.pdf"
SEBI_MASTER_2024 = "https://www.sebi.gov.in/sebi_data/attachdocs/jun-2024/1719488538007.pdf"
SEBI_MASTER_2026 = "https://www.sebi.gov.in/sebi_data/attachdocs/mar-2026/1774024028162.pdf"
SCRA = (
    "https://www.ifsca.gov.in/Document/Legal/"
    "75-the-securities-contracts-regulation-act-195612092020035255.pdf"
)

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

ACT_2024_HOLDING = Source(
    FINANCE_ACT_2024,
    "[Finance (No. 2) Act, 2024, section 3, amending section 2 of the Income-tax Act, 1961] "
    "(b) in clause (42A), with effect from the 23rd day of July, 2024,\u2013\u2013 (i) in the "
    "opening portion, for the words “thirty-six months”, the words “twenty-four months” shall be "
    "substituted and shall be deemed to have been substituted; (ii) in the first "
    "proviso,\u2013\u2013 (A) the brackets and words “(other than a unit)” shall be omitted and "
    "shall be deemed to have been omitted;",
)
ACT_2024_50AA = Source(
    FINANCE_ACT_2024,
    "[Section 21, amending section 50AA:] “Notwithstanding anything contained in clause (42A) "
    "of section 2 or section 48, where the capital asset— (a) is a unit of a Specified Mutual "
    "Fund acquired on or after the 1st day of April, 2023 or a Market Linked Debenture;",
)
ACT_2024_NEW_DEFINITION = Source(
    FINANCE_ACT_2024,
    "(b) in the Explanation, for clause (ii), the following clause shall be substituted with "
    "effect from the 1st day of April, 2026, namely:\u2013\u2013 \u2018(ii) “Specified Mutual "
    "Fund” means,\u2013\u2013 (a) a Mutual Fund by whatever name called, which invests more than "
    "sixty-five per cent. of its total proceeds in debt and money market instruments; or (b) a "
    "fund which invests "
    "sixty-five per cent. or more of its total proceeds in units of a fund referred to in "
    "sub-clause (a):",
)
MEMO_2024_HOLDING = Source(
    MEMO_2024,
    "[Memorandum explaining the Finance (No. 2) Bill, 2024] For all listed securities, the "
    "holding period is proposed to be 12 months and for all other assets, it shall be 24 months.",
)
MEMO_2024_GOLD = Source(
    MEMO_2024,
    "The requirement of investment of not more than 35% in equity shares has also impacted "
    "other funds which are not debt-oriented funds, but invest below 35% in equity shares. Such "
    "funds which are adversely impacted include Exchange Traded Funds (ETFs), Gold Mutual Funds "
    "and Gold ETFs.",
)
MEMO_2024_FROM_AY = Source(
    MEMO_2024,
    "The above amendment under clause (ii) of Explanation of section 50AA is proposed to be "
    "brought into effect from 1st day of April, 2026 and shall be applicable from AY 2026-27 "
    "onwards.",
)
SCRA_UNITS = Source(
    SCRA,
    "[Securities Contracts (Regulation) Act, 1956, section 2] (h) “securities” include— [...] "
    "(id) units or any other such instrument issued to the investors under any mutual fund "
    "scheme;",
)
ACT_2025_HOLDING = Source(
    INCOME_TAX_ACT_2025,
    "[Income-tax Act, 2025, section 2] (101)(a) “short-term capital asset” means a capital "
    "asset held by an assessee for not more than twenty-four months immediately preceding the "
    "date of its transfer; and (b) where the capital asset is a\u2013\u2013 (i) security listed in "
    "a recognised stock exchange in India; or [...] the provisions of sub-clause (a) shall have "
    "effect, as if for the words “twenty-four months”, the words “twelve months” had been "
    "substituted;",
)
ACT_2025_SECURITY = Source(
    INCOME_TAX_ACT_2025,
    "(B) “security” shall have the same meaning as assigned to it in section 2(h) of the "
    "Securities Contracts (Regulation) Act, 1956;",
)
ACT_2025_76 = Source(
    INCOME_TAX_ACT_2025,
    "76. (1) Irrespective of anything contained in section 2(101) or section 72, the gains on "
    "the transfer or redemption or maturity, of a capital asset as mentioned in sub-section (2) "
    "shall be treated as short-term capital gains [...] (2) For the purposes of sub-section (1), "
    "the capital asset shall be— (a) a unit of a Specified Mutual Fund acquired on or after the "
    "1st April, 2023 or a Market Linked Debenture;",
)
ACT_2025_SPECIFIED = Source(
    INCOME_TAX_ACT_2025,
    "(b) “Specified Mutual Fund” means a Mutual Fund, by whatever name called, which invests "
    "more than 65% of its total proceeds in debt and money market instruments or a fund which "
    "invests 65% or more of its total proceeds in units of such Mutual Fund,",
)
ACT_2025_197 = Source(
    INCOME_TAX_ACT_2025,
    "197.(1) Where the total income of an assessee includes any income arising from the transfer "
    "of a long-term capital asset which is chargeable under the head “Capital gains”, [...] (b) "
    "income-tax calculated on such long-term capital gains at the rate of 12.5%.",
)
ACT_2025_EQUITY_FUND = Source(
    INCOME_TAX_ACT_2025,
    "[Section 198] (8) For the purposes of this section, the expression “equity oriented fund” "
    "means a fund set up under a scheme of a mutual fund [...] (ii) in any other case, a minimum "
    "of 65% of the total proceeds of such fund is invested in the equity shares of domestic "
    "companies listed on a recognised stock exchange,",
)
SEBI_2024_GOLD = Source(
    SEBI_MASTER_2024,
    "[SEBI Master Circular for Mutual Funds, 27 Jun 2024] 3.2.1 A Gold Exchange Traded Fund "
    "(GETF) Scheme shall invest primarily in: 3.2.1.1 Gold and [...] 3.2.1.2 Gold related "
    "instruments.",
)
SEBI_2024_SILVER = Source(
    SEBI_MASTER_2024,
    "3.3.2 A Silver ETF scheme shall invest at least 95% of the net assets of the scheme in: "
    "[...] 3.3.2.1 Silver and 3.3.2.2 Silver related instruments.",
)
SEBI_2026_ALLOCATION = Source(
    SEBI_MASTER_2026,
    "[SEBI Master Circular for Mutual Funds, 20 Mar 2026, 4.2.2, Asset Allocation] A Gold "
    "Exchange Traded Fund (Gold ETF) Scheme shall invest at least 95% of the net assets of the "
    "scheme in: a) Gold and b) Gold related instruments [...] A Silver ETF scheme shall invest at "
    "least 95% of the net assets of the scheme in: a) Silver and b) Silver related instruments.",
)
SEBI_2026_LISTED = Source(
    SEBI_MASTER_2026,
    "[Liquidity] a) Units of Gold/ Silver ETFs shall be listed on the recognized Stock "
    "Exchange(s).",
)

# Set-off and carry forward of capital losses, read on 21 Nov 2026. Section 74 of the 1961 Act,
# whose manner section 536(2)(n) of the 2025 Act keeps for losses brought from before
# 1 Apr 2026, could not be read as in force: incometaxindia.gov.in answered 403 and India Code
# holds only the Act as enacted in 1961. CBDT's instructions for the ITR-2 return state the
# manner instead.
ITR2_INSTRUCTIONS = (
    "https://www.incometax.gov.in/iec/foportal/sites/default/files/2021-05/"
    "Instructions_ITR2_AY2021_22.pdf"
)
ITR2_VALIDATION_2026 = (
    "https://www.incometax.gov.in/iec/foportal/sites/default/files/2026-05/"
    "CBDT__e-Filing_ITR%202_Validation%20Rules_AY%202026-27_V1.0.pdf"
)

ACT_2025_108 = Source(
    INCOME_TAX_ACT_2025,
    "[Income-tax Act, 2025] 108. [...] (2) Where the net result of computation of income made "
    "for any tax year under sections 72 to 90 in respect of— (a) any short-term capital "
    "asset is a loss, such loss shall be set off against the income, computed in respect of any "
    "other capital asset for that year; (b) any long-term capital asset is a loss, such loss "
    "shall be set off against the income computed in respect of any other long-term capital "
    "asset for that year.",
)
ACT_2025_109 = Source(
    INCOME_TAX_ACT_2025,
    "109. [...] (2) For any tax year, the loss under the head “Capital gains” shall not "
    "be set off against income under any other head.",
)
ACT_2025_111 = Source(
    INCOME_TAX_ACT_2025,
    "111.(1)(a) Where for any tax year, loss computed under the head “Capital gains” "
    "cannot be wholly set off against the income under the head “Capital gains” as per "
    "section 108, so much of the loss not so set off or the whole loss, as the case may be, shall "
    "be carried forward to the following tax year and shall be set off in the following "
    "manner— (i) if such loss relates to a short-term capital asset, it shall be set off only "
    "against the income under the head “Capital gains”, if any, assessable for that tax "
    "year in respect of any other capital asset; (ii) if such loss relates to a long-term capital "
    "asset, it shall be set off only against the income under the head “Capital gains”, "
    "if any, assessable for that tax year in respect of any other long-term capital asset; and "
    "(b) if the loss cannot be wholly so set off under clause (a), the amount of loss not so set "
    "off shall be carried forward to the following tax year and so on. (2) No loss shall be "
    "carried forward under this section for more than eight tax years immediately succeeding the "
    "tax year for which the loss was first computed.",
)
ACT_2025_121 = Source(
    INCOME_TAX_ACT_2025,
    "121. Irrespective of anything contained in this Chapter, no loss which has not been "
    "determined in pursuance of a return filed under section 263(1), shall be carried forward "
    "and set off under section 111(1) or 112(1) or 113(2) or 114(2) or 115(2).",
)
ACT_2025_198 = Source(
    INCOME_TAX_ACT_2025,
    "198.(1) Irrespective of anything contained in section 197, the tax payable by an assessee "
    "on his total income shall be determined as per the provisions of sub-section (2), if— "
    "(a) the total income includes any income chargeable under the head “Capital "
    "gains”; [...] (2) The tax payable by the assessee on the total income referred to in "
    "sub-section (1) shall be the aggregate of— (a) income-tax calculated on such long-term "
    "capital gains exceeding ₹ 125000 at the rate of 12.5%;",
)
ACT_2025_536 = Source(
    INCOME_TAX_ACT_2025,
    "[Section 536(2)] (n) any amount of loss under the head capital gains, whether related to a "
    "long-term capital asset or a short term capital asset, referred to in section 74 of the "
    "repealed Income-tax Act, brought forward from the tax year beginning before the 1st April, "
    "2026 had the Income-tax Act, 1961 not been repealed, shall be carried forward and set off, "
    "in accordance with the manner provided in the repealed Income-tax Act, against the income "
    "under the head “Capital gains” computed under this Act for any tax year beginning "
    "on or after the 1st April, 2026 upto eight financial years immediately succeeding the "
    "financial year in which such loss was first computed under the repealed Income-tax Act;",
)
ITR2_ANY_CATEGORY = Source(
    ITR2_INSTRUCTIONS,
    "[CBDT, Instructions to Form ITR-2 (AY 2021-22), Schedule CG, Part E: intra\u2010head set off "
    "of current year capital losses with current year capital gains] The Schedule separates "
    "different category of capital gains (long\u2010term and "
    "short\u2010term) into different baskets according to rate at which the same is chargeable to "
    "tax. [...] The assessee may set off the capital loss of row \u2018i' with any category of "
    "capital gains in column \u20181\u2019 except that the long\u2010term capital loss can only be "
    "adjusted with any long\u2010term capital gains only.",
)
ITR2_ORDER = Source(
    ITR2_INSTRUCTIONS,
    "Loss from any source should first be set off against income from any other source, under "
    "the same head of income, for the current year (intra\u2010head set\u2010off). Thereafter, "
    "remaining loss under various heads of income can be set off against income computed under "
    "other heads, for the current year as provided for in the Schedule CYLA (inter\u2010head "
    "set\u2010off). Losses brought forward from earlier years under certain heads can also be set "
    "off from remaining income for the current year under other heads, as provided for in the "
    "Schedule BFLA.",
)
ITR2_BROUGHT_FORWARD = Source(
    ITR2_INSTRUCTIONS,
    "[Schedule BFLA] The positive income remaining after set off of current year losses, as per "
    "Schedule CYLA, under various heads of income for the current year should be mentioned in "
    "column (1) [...] Brought forward short\u2010term capital loss can be set off against any "
    "item of short\u2010term or long\u2010term capital gains. However, brought forward "
    "long\u2010term capital loss can only be set off against an item of long\u2010term capital "
    "gains.",
)
ITR2_ENTIRE_LOSS = Source(
    ITR2_VALIDATION_2026,
    "[CBDT, e-Filing ITR 2 Validation Rules, AY 2026-27] In Schedule CG, Table E, the entire "
    "loss should be set off with gains available for set off.",
)
ITR2_TABLE_E = Source(
    ITR2_INSTRUCTIONS,
    "[CBDT, Instructions to Form ITR-2 (AY 2021-22), page 18, Schedule CG, Part E] The figures "
    "in column 1 list out the categories of capital gains against which capital losses of the "
    "current year can be set off. Similarly figures in row \u2018i' provides for different "
    "categories of capital losses of the current year which can be set off against capital "
    "gains in column 1. The figures in row \u2018i' and column \u20181\u2019 are derived from "
    "addition of figures computed at relevant items of Schedule CG as indicated. Thus, "
    "(A2e*+A3a*+A7a*) is addition of short\u2010term capital gains reported at items Nos. A2e, "
    "A3a and A7a [...] Further, if (A2e* + A3a* + A7a*) represents a negative figure it should "
    "be filled in cell \u20182i\u2019 and if it is a positive figure it should be filled in cell "
    "\u20181ii\u2019.",
)
ITR2_112A_NET = Source(
    ITR2_INSTRUCTIONS,
    "[CBDT, Instructions to Form ITR-2 (AY 2021-22), page 16, Schedule CG] Please note that "
    "separate computation of capital gains should be made for scrip or units of mutual fund "
    "sold during the year as per Schedule 112A and 115AD(1)(b)(iii) proviso. [...] The net "
    "capital gains should be aggregated and will be auto populated to B4a and B7a of Schedule "
    "CG. Thereafter, tax shall be charged at a flat rate of 10% in Schedule SI on the aggregate "
    "LTCG, as reduced by Rupees One lakh, for the purpose of tax computation after giving "
    "benefit of Rs. 1 Lakh each u/s 112A and 115AD(1)(b)(iii).",
)
ITR2_SCHEDULE_SI = Source(
    ITR2_INSTRUCTIONS,
    "[CBDT, Instructions to Form ITR-2 (AY 2021-22), page 39] Schedule\u2010SI \u2013 Income "
    "chargeable to tax at special rates [...] The amount under various types of incomes has to "
    "be taken from the amounts mentioned in the relevant Schedules i.e. Schedule OS or Schedule "
    "BFLA, as indicated against each type of income.",
)
ITR2_BASKETS_2026 = Source(
    ITR2_VALIDATION_2026,
    "[CBDT, e-Filing ITR 2 Validation Rules, AY 2026-27, rules 551 to 561] In Table E of "
    "Schedule CG, Sum of amount of set off claimed cannot exceed the income available for set "
    "off- STCG 20%. [...] In Table E of Schedule CG, Sum of amount of set off claimed cannot "
    "exceed the income available for set off- STCG Applicable rates%. [...] In Table E of "
    "Schedule CG, Sum of amount of set off claimed cannot exceed the income available for set "
    "off- LTCG 12.5%. [...] In Table E of Schedule CG, Sum of amount of set off claimed cannot "
    "exceed the losses available for set off- STCL20%. [...] In Table E of Schedule CG, Sum of "
    "amount of set off claimed cannot exceed the losses available for set off- LTCL 12.5%",
)
