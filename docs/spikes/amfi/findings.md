# AMFI file format spike (Phase 0, item 3)

Date: 16 Nov 2026 IST. Fetched 16:29 to 16:34 IST (10:59 to 11:04 UTC). About 20 requests, most of them small page and script fetches to find the endpoints. Requests were spaced 3 to 8 seconds apart, with User-Agent `Mozilla/5.0 (compatible; research-spike)`.

Labels: **observed** means seen in a file or response fetched today. **assumed** means not verified.

Fixtures and the fetch script live in `spikes/amfi/`. Run `python3 spikes/amfi/fetch.py --help`. `analyze` reproduces the NAVAll counts below from a saved `NAVAll.txt`.

## 1. NAVAll.txt

### Transport (observed)

| Item | Value |
|---|---|
| Plan URL | `https://www.amfiindia.com/spages/NAVAll.txt` |
| Redirect | `302` to `https://portal.amfiindia.com/spages/NAVAll.txt`. The 302 body is HTML, 169 bytes. |
| Final status | `200` over HTTP/2 |
| Content-Type | `text/plain` (no charset) |
| Last-Modified | `Mon, 16 Nov 2026 09:24:31 GMT`, which is 14:54:31 IST |
| ETag | `"2bde1e49ac75dd1:0"` |
| Content-Length | 1,530,437 bytes (no Content-Encoding, so not gzipped) |
| Cache headers | none (no Cache-Control, no Expires) |
| Encoding | UTF-8, no BOM. Non-ASCII characters present: `’` (U+2019) in category lines and `–` (U+2013). |
| Line endings | CRLF on every line (18,259 CRLF, 0 bare LF, 0 bare CR). The file ends with `CRLF CRLF`. |
| Lines | 18,260 when split on CRLF (the last two are empty) |

The portal's `nav-download` page (`https://www.amfiindia.com/net-asset-value/nav-download`) links to the same `portal.amfiindia.com/spages/NAVAll.txt`. AMFI has moved to a Next.js site, and the old URL still redirects.

### Layout (observed)

Header, then repeating groups. In the sketch below `<SP>` means a single space character and every line ends in CRLF:

```
Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date
<SP>
Open Ended Schemes(Children’s Fund - Childrens' Fund)
<SP>
Axis Mutual Fund
<SP>
135762;INF846K01WO1;-;Axis Children's Fund;Direct Plan;Growth Option;31.0814;13-Nov-2026
135765;INF846K01WP8;-;Axis Children's Fund;Direct Plan;IDCW Option;28.6316;13-Nov-2026
...
<SP>
Bandhan Mutual Fund
<SP>
...rows...
<SP>
Open Ended Schemes(Debt Scheme - Banking and PSU Fund)
<SP>
Aditya Birla Sun Life Mutual Fund
<SP>
```

Columns, in order, separated by `;` (8 columns, so 7 semicolons on every data row, no quoting, no semicolons inside names):

1. `Scheme Code`: always 6 digits, range 100033 to 154885. Unique per row (0 duplicates).
2. `ISIN Div Payout/ ISIN Growth` (note the space after the slash): the growth ISIN, or the payout ISIN for IDCW plans.
3. `ISIN Div Reinvestment`.
4. `Scheme Name`.
5. `Plan`: `Direct Plan`, `Regular Plan` or empty.
6. `Option`: free text such as `Growth`, `Growth Option`, `GROWTH`, `IDCW`, `IDCW Option`, `Monthly IDCW`, or empty. There are many spellings, so do not match exact strings.
7. `Net Asset Value`.
8. `Date`: `DD-Mon-YYYY` with an English month abbreviation and zero-padded day (`13-Nov-2026`).

Line kinds (observed counts):

| Kind | Count | How to recognise |
|---|---|---|
| Header | 1 | First line |
| Data rows | 14,455 | 7 semicolons |
| Category lines | 104 | No semicolon, starts with `Open Ended Schemes(`, `Close Ended Schemes(` or `Interval Fund Schemes(`. The text in brackets is usually `Category - Sub-category` (for example `Debt Scheme - Liquid Fund`), but some have no dash (`Growth`, `Income`, `ELSS`, `Gilt`). |
| AMC lines | 1,198 | No semicolon, not a category line. Ends in `Mutual Fund` except `ASK MUTUAL FUND` and `IL&FS Mutual Fund (IDF)`. 56 distinct AMCs, each repeated once per category block. |
| Separator lines | 2,502 | 2,500 are a single space, 2 are truly empty (the last two lines). A parser that tests `line == ""` will read the space lines as AMC names. Use `line.strip() == ""`. |

Nesting: category line, then AMC line, then rows, then (after a separator) the next AMC line or the next category line. Category and AMC are given only by position. Rows carry no category of their own.

### Values (observed)

- **Scheme count:** 14,455 data rows, each a distinct scheme code (one plan and option each).
- **NAV:** plain decimal, `.` separator, no thousands separator, no sign. Decimal places vary: 4 dp on 11,129 rows, 2 dp on 1,083, 3 dp on 1,041, 8 dp on 389, 1 or 5 to 7 dp on 106, and 707 have no decimal point at all (`0`, `10`). The largest NAV is 2,540,201.9508. Parse as `Decimal`, never float.
- **`N.A.` NAVs:** none. The strings `N.A.`, `NA` and `N/A` do not occur anywhere in the file. Missing NAVs appear as zeros instead: 241 rows have NAV `0` or `0.0000` (segregated portfolios such as `Franklin India Credit Risk Fund (No. of segregated portfolios-3)` and `UTI - Credit Risk Fund (Segregated - 06032020)`, plus some matured series). A zero NAV must be treated as "no NAV", not stored as a price.
- **ISIN column 2:** 13,650 valid ISINs (`IN` plus 10 alphanumerics), 805 are `-` (no ISIN).
- **ISIN column 3:** 9,840 are `-`, 4,604 are valid, and 11 are invalid values that a strict regex rejects. `Redeemed` (9 rows, all IL&FS Infrastructure series). `HDFCNIVODG` (1 row, `152713 HDFC NIFTY100 Low Volatility 30 Index Fund`). `INF178L01BT0 ` with a trailing space (1 row, `133786 Kotak Corporate Bond Fund`, whose column 2 is `-`). Trim fields.
- **Both ISINs `-`:** 170 rows.
- **Empty fields:** `Plan` is empty on 5,712 rows and `Option` on 5,716. Both are empty on 5,626 rows (old fixed-term and matured schemes). Empty means `;;` with nothing between. No other column is ever empty.
- **Duplicates:** no duplicate scheme code, so no duplicate `(scheme_code, date)`. 5 ISINs are shared by 2 different scheme codes (Nippon India Fixed Horizon Fund XXXVI and XXXVII Series 9, Reliance Dual Advantage Fixed Tenure Fund IX Plan C, Reliance Fixed Horizon Fund XXVII Series 7 and 8), so ISIN is not a unique key. The triple `(name, plan, option)` repeats under different codes (1,458 repeated keys, for example two `Axis Children's Fund;Direct Plan;Growth Option` rows with different codes and NAVs), so name is not a key either.
- **Names:** 37 rows have runs of multiple spaces (`Bandhan Gilt    Fund`). Names contain parentheses, `&`, `-`, `,` and apostrophes. No double quotes. The longest line is 215 characters. AMC casing is inconsistent (`quant Mutual Fund`, `ASK MUTUAL FUND`).
- **Category labels** mix two SEBI naming eras. Labels such as `Income/Debt Oriented Schemes - Liquid Fund` and `Debt Scheme - Liquid Fund` both appear, for different schemes. 104 distinct category lines today.

### Dates and stale rows (observed, file fetched Mon 16 Nov 2026 16:29 IST)

| Date | Rows | Note |
|---|---|---|
| 15-Nov-2026 (Sunday) | 712 | Mostly liquid funds (408 rows) and overnight funds (284 rows), by category |
| 14-Nov-2026 (Saturday) | 10 | Includes Capitalmind schemes |
| 13-Nov-2026 (Friday) | 8,086 | The normal latest business day cohort |
| 12-Nov-2026 | 16 | |
| Before 13-Nov-2026 | 5,647 | 5,396 of these are dated before 2026. The oldest is 02-Oct-2008. 836 distinct dates in the whole file. |

- Rows older than the file's maximum date (15-Nov): 13,743 of 14,455 (95%). This is the wrong stale test, because the maximum is a Sunday that only about 5% of schemes publish for.
- Rows older than the latest business day (13-Nov): 5,647 (39%). Of these, 5,514 have a non-zero NAV. These are wound-up, matured or closed schemes that AMFI keeps listing with their last NAV, for example `130565 IL&FS Infrastructure Debt Fund Series 1A`, NAV 1680494.0463, dated 31-Dec-2018.
- So stale is a per-scheme fact, and a large static tail is normal. A staleness alert must key on the schemes the user holds and on each scheme's own publishing history, not on the global date.

### Odd rows a naive parser breaks on (observed, all present in the fixture)

1. Lines of a single space between groups.
2. `Redeemed`, `HDFCNIVODG` and a trailing-space ISIN in the second ISIN column.
3. NAV `0` and `0.0000`, and integer NAVs (`10`) with no decimal point.
4. NAVs with 8 decimal places, and NAVs above 1,000,000.
5. Empty `Plan` and `Option`.
6. Both ISINs `-`.
7. Weekend dates (14 and 15 Nov) beside Friday dates in one file.
8. Dates as old as 2008.
9. A category line with a non-ASCII apostrophe, and names with repeated spaces.
10. The same ISIN on two scheme codes.
11. A trailing `CRLF CRLF` at the end of the file.
12. AMC lines that are not `... Mutual Fund` (`ASK MUTUAL FUND`, `IL&FS Mutual Fund (IDF)`) or start in lower case (`quant`).

The fixture `spikes/amfi/fixtures/navall-sample.txt` is 254 lines, 149 data rows, 11 category lines, 27 AMC blocks (16 distinct AMCs). It is a selection of whole blocks, truncated to a few rows per block, with the original bytes (CRLF, single-space separators). A `.gitattributes` beside it disables line-ending conversion. It does not contain `N.A.` because the real file has none.

## 2. NAV history

### Where it lives (observed)

AMFI's new site (`www.amfiindia.com/net-asset-value/nav-download`, a Next.js app) still opens the legacy ASP.NET endpoint in a new tab. The page JavaScript builds the URLs, which is how the parameters below were read.

```
https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx?frmdt=DD-Mon-YYYY&todt=DD-Mon-YYYY&mf=<id>[&tp=<1|2|3>]
```

- `mf`: AMC id from the page's dropdown (76 options). Examples: `3` Aditya Birla Sun Life, `9` HDFC, `22` SBI, `53` Axis, `41` Quantum, `64` PPFAS, `62` 360 ONE, `85` Abakkus.
- `tp`: scheme type filter, `1` open ended, `2` close ended, `3` interval. Optional. Read from page JavaScript, not tested.
- Date format is `DD-Mon-YYYY`.
- Single date for all AMCs (the page's "all" mode): `?frmdt=30-Oct-2026` with no `mf` and no `todt`. Observed: 200, 1,195,680 bytes, 8,801 schemes, one date, 55 AMC blocks. Adding `tp` is **assumed** to work (the page script does it).
- No authentication or cookie is needed. The response sets an `ASP.NET_SessionId` cookie, which was ignored.
- A second API exists at `https://www.amfiindia.com/api/nav-history?query_type=...` (found in page JavaScript, not called). The page says it covers 5 year windows and data from 2010-01-01. It is a candidate for deep backfill, **assumed**, untested.
- `mfapi.in` exists as a community mirror. It was not used.

### Requests made (observed)

| Request | Result |
|---|---|
| `frmdt=01-Nov-2026&todt=05-Nov-2026&mf=3` (5 days) | 200, 219,231 bytes, `text/plain`, `content-disposition: inline; filename=NAVHistoryReport161126.txt` (the name carries the download date as DDMMYY, not the window) |
| `frmdt=01-Aug-2026&todt=30-Oct-2026&mf=3` (91 days inclusive) | 200, 3,290,201 bytes, 25,036 rows, 412 scheme codes, 91 dates |
| `frmdt=01-Aug-2026&todt=31-Oct-2026&mf=3` (92 days inclusive) | 200, 3,292,249 bytes, 25,052 rows, 92 dates |
| `frmdt=01-Jul-2026&todt=05-Nov-2026&mf=3` (128 days inclusive) | **302** to `https://www.amfiindia.com/net-asset-value/nav-download`. The body is a 171 byte "Object moved" HTML page. Not a 4xx. The redirect was not followed. |
| `frmdt=30-Oct-2026` (all AMCs, one day) | 200, 1,195,680 bytes |

### Window limit (observed, partly)

- The AMFI page states "maximum period of 90 days at a time", and its script rejects a range when `(to - from) in days + 1 > 90`.
- The server did **not** enforce that exactly. Windows of 91 and 92 days inclusive returned data. A 128 day window returned a 302 to an HTML page, with no error text.
- Where the real cutoff sits between 93 and 127 days was not probed. **Use at most 90 days inclusive** to match the documented rule. Treat any 3xx, and any body that does not start with `Scheme Code;`, as a failed request, never as an empty result.

### Response format (observed), and how it differs from NAVAll.txt

```
Scheme Code;NAV Name;Plan;Option;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Net Asset Value;Date
<empty>
Open Ended Schemes ( Equity Scheme - Multi Cap Fund )
<empty>
<empty>
Aditya Birla Sun Life Mutual Fund
148921;Aditya Birla Sun Life Multi-Cap Fund-Direct Growth;Direct Plan;GROWTH;INF209KB1Y49;;21.91;02-Nov-2026
```

| Aspect | NAVAll.txt | History download |
|---|---|---|
| Column order | Code;ISIN1;ISIN2;Name;Plan;Option;NAV;Date | Code;Name;Plan;Option;ISIN1;ISIN2;NAV;Date |
| Header spelling | `ISIN Div Payout/ ISIN Growth` (space) | `ISIN Div Payout/ISIN Growth` (no space) |
| Missing ISIN | `-` | empty string (`;;`) |
| Category line | `Open Ended Schemes(Debt Scheme - Liquid Fund)` | `Open Ended Schemes ( Equity Scheme - Multi Cap Fund )` (spaces inside the brackets) |
| Separator lines | a single space | truly empty lines, sometimes two in a row |
| Rows per scheme | one (latest NAV) | one per calendar day the scheme published, including weekend days for daily publishers |
| Duplicate (code, date) | none | none |
| NAV precision | mixed, 0 to 8 dp | 2, 3 or 4 dp in the 5-day sample |
| Line endings | CRLF | CRLF |

Both files can share one parser if it maps columns by header name and strips fields. The history file is ordered by category, AMC, scheme code, then date, in the sample. NAVAll and history NAVs for the same scheme and date were **not** cross-checked, because the fetched windows do not overlap NAVAll's dates. The history sample is `spikes/amfi/fixtures/history-sample.txt` (41 lines, the first two category blocks of the 5-day Aditya Birla Sun Life response).

## 3. TER

### Where it is published (observed)

Page: `https://www.amfiindia.com/ter-of-mf-schemes`. It has no static file link. The page calls JSON and Excel endpoints.

- Months for a financial year: `GET https://www.amfiindia.com/api/populate-ter-month?year=2026-2027` returns `[{"MonthYear":"November-2026","MonthNumber":"11-2026"}, ...]`. The year is the financial year string. `year=2026` and `year=2026-27` return `[]`.
- Download: `GET https://www.amfiindia.com/api/populate-te-rdata-revised?MF_ID=All&Month=11-2026&strCat=-1&strType=-1&excel=true`.
- With `page` and `pageSize` instead of `excel=true` it returns paged JSON. **Assumed** from page script, not called.
- One file downloaded: HTTP 200, `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `Content-Disposition: attachment; filename=ter_revised_11-2026.xlsx`, 2,121,634 bytes, `X-Powered-By: Express`.

### Format (observed)

- One sheet. Header with 15 columns: `NSDL Scheme Code`, `Scheme Name`, `Scheme Type`, `Scheme Category`, `TER Date`, then for the Regular Plan and again for the Direct Plan: `Base Expense Ratio (BER) (%)`, `Brokerage cost (%)`, `Transaction Cost incurred for the purpose of execution of trade (%)`, `Statutory Levies (including GST) (%)`, `Total TER (%)`.
- 28,424 rows below the header. 28,412 are data. The last 12 are disclaimer text in column A with empty cells.
- One row **per scheme per day**. `TER Date` is an Excel serial number (`46327` is 2026-11-01). The November 2026 file holds 1 to 15 Nov, so it runs to the day before the fetch. About 2,184 distinct schemes (2,196 distinct column A values minus 12 disclaimer rows).
- The scheme key is the **NSDL Scheme Code** (for example `360O/O/H/BHF/23/07/0007`). It is not the AMFI scheme code, and there is no ISIN column. Joining TER to NAV rows needs a name and category match or a mapping table.
- Values are plain numbers in percent (`2.19` means 2.19%).
- Regular and Direct columns sit side by side in one row, so one TER row maps to two AMFI scheme codes.

## 4. Publish time

**Observed today.** At 16:29:43 IST on Mon 16 Nov 2026 the file's `Last-Modified` was 14:54:31 IST the same day (09:24:31 GMT). Its newest NAV date was Sunday 15 Nov (712 rows), the main cohort was Friday 13 Nov (8,086 rows), and no row carried 16 Nov. So at 14:54 on Monday the file held the weekend's liquid fund NAVs but not Monday's.

**Still open: the three-night observation.** One reading cannot say when the NAVs for day D appear. The plan's slots (21:30, 23:30, then 07:30 and 10:30 next day) are **assumed**, not confirmed. The 14:54 modification time on a day with no new NAV date suggests the file is rewritten during the day as AMCs file, not dropped once a night. That is a single data point and is **assumed**.

**How the scheduled job will answer it.** From its first deploy, the `AMFI NAV` job should fetch every 30 minutes from 18:00 to 12:00 IST and log, per fetch: IST fetch time, `Last-Modified`, `ETag`, `Content-Length`, the maximum NAV date, the number of rows at that maximum date, and the number of rows at the previous business day. After three nights, the first fetch where the row count for day D passes 90% of the day D-1 count gives that night's publish time. `Last-Modified` is trusted only if it moves in step with those counts. Only the one NAVAll URL is fetched.

## 5. Where the plan is wrong or unproven

1. **Columns.** The plan says scheme code, two ISIN columns, scheme name, NAV and date. The file has 8 columns, with separate `Plan` and `Option` columns between name and NAV. The two ISIN columns come before the name. The history file uses a different column order again.
2. **`N.A.` values.** Not present in the file. Missing NAVs are `0` or `0.0000`, and missing ISINs are `-`. Invalid ISIN text such as `Redeemed` also occurs.
3. **Blank lines.** They are one-space lines, not empty. "Tolerates blank lines" must mean `strip() == ""`.
4. **Row count check.** "Within 10% of the previous file" is workable, but the file has a permanent tail of about 5,600 closed or matured schemes. Rows dated before the latest business day are 39% of the file and are normal, so the count is a poor stale detector.
5. **Stale-date detection.** "Knows about holidays" is not enough. The file's own maximum date is a Sunday, because liquid and overnight funds publish daily. Judge staleness per scheme against its own recent history.
6. **Upsert key `(scheme_code, nav_date)`.** Correct. Scheme code is unique in the file. ISIN and name are not unique.
7. **History window.** The 90 day rule is AMFI's stated rule, but the server accepted 92 days and then redirected (302) at 128 days, with no error. A redirect to an HTML page must count as failure. A single-date all-AMC download (`frmdt` only, about 1.2 MB and 8,800 schemes) is another backfill shape. Which shape is better is a design choice for the backfill job.
8. **TER.** "AMFI TER files" is one XLSX per month from an API behind the page. It has daily rows and an NSDL scheme code with no AMFI code or ISIN, so the join to `scheme` is not free.
9. **Publish times.** The 21:30 to 10:30 slots are unverified (section 4).
10. **Redirect.** `www.amfiindia.com/spages/NAVAll.txt` redirects to `portal.amfiindia.com`. The HTTP client must follow it, or the configured URL must change.

## 6. What the parser must handle

- [ ] Follow the 302 from `www.amfiindia.com/spages/NAVAll.txt` to `portal.amfiindia.com`.
- [ ] Decode as UTF-8, no BOM. Split on CRLF. Keep the raw file untouched, with its hash.
- [ ] Read the header and map columns by name. Fail loudly if the header changes. NAVAll and history have different orders.
- [ ] Treat a line with exactly 7 semicolons as a data row. Do not use blank-line or `Mutual Fund` suffix tests to find structure.
- [ ] Skip separator lines with `strip() == ""` (a single space is the common case).
- [ ] Recognise category lines by the prefix `Open Ended Schemes`, `Close Ended Schemes` or `Interval Fund Schemes`, allowing an optional space before `(`. Keep the bracket text as the raw category. Accept both naming eras.
- [ ] Treat any other no-semicolon line as an AMC name. Carry the current category and AMC down to the rows that follow.
- [ ] Strip every field. A real ISIN field has a trailing space.
- [ ] Parse `DD-Mon-YYYY` with English month names, independent of locale.
- [ ] Parse NAV as `Decimal`. Accept integers (`0`, `10`), 1 to 8 decimals, and values over 1,000,000.
- [ ] Treat NAV `0` or `0.0000` as "no NAV". Treat any non-numeric NAV (such as the `N.A.` the plan expects, not seen today) as "no NAV" too. Store the row, do not store a price.
- [ ] Validate ISINs with `^IN[A-Z0-9]{10}$`. `-`, empty, `Redeemed` and `HDFCNIVODG` become null. Do not drop the row.
- [ ] Allow empty `Plan` and `Option`.
- [ ] Key on `scheme_code`. Do not assume ISIN or name is unique.
- [ ] Do not infer staleness from the global maximum date. Store each row's own date.
- [ ] Accept weekend dates and dates back to 2008 in the same file.
- [ ] Reject the response, and do not parse it as an empty file, if the status is not 200 after redirects or the body does not begin with `Scheme Code;`.
- [ ] For history, expect empty-string missing ISINs, spaces inside the category brackets, and several rows per scheme code (one per date).
- [ ] For history windows, send at most 90 days inclusive and treat any redirect as an error.
- [ ] For TER, read the XLSX (needs an XLSX reader), skip the 12 trailing disclaimer rows, expect many daily rows per scheme, and key on the NSDL scheme code, not the AMFI scheme code.
