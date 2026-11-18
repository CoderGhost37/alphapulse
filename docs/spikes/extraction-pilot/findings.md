# R0 extraction pilot on two public documents

Date: 18 Nov 2026 IST. Provider: OpenAI. Two paid calls, no retries.

This pilot sent one theme-extraction request per public document to OpenAI and checked every quote that came back under `quote-check/1`. It is the public half of the R0 extraction trial. The RBI policy statement is missing because RBI's file server refused the VPS, and the broker report stayed local because its terms call it confidential. Two documents measure cost and the quote-check pass rate on those documents. They do not measure recall, accuracy in general, or a monthly budget.

The full pack, request bodies, raw responses, replay outputs and review sheets are on the VPS in `.data/extraction-trial/` and `.data/extraction-live/r0-public-pilot/`. They are not committed, because the responses hold the documents' text.

## Request

| Setting | Value |
|---|---|
| Endpoint | `POST /v1/responses` |
| Model | `gpt-6.2-sol`, reasoning effort `low` |
| Output | Strict `json_schema` (`r0_theme_batch_v1`), at most 12 themes, 1 to 3 quotes and up to 8 sectors each |
| Prompt | `r0-theme-en/1` |
| Other | `store: false`, `service_tier: default`, `max_output_tokens: 24000`, prompt caching off |
| Input | One user message: a header part, then one part per physical page with its stored text exactly as parsed |

## Results

| Document | Pages | Input / output tokens | Cost at published rates | Proposals | Quotes found | Awaiting review | Auto-rejected | Time |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| IMF World Economic Outlook, Oct 2026, Chapter 1 | 46 | 60,448 / 2,855 | US$0.149 | 9 | 15 of 15 | 9 | 0 | 33 s |
| Budget at a Glance 2026-2027 | 25 | 23,350 / 2,736 | US$0.074 | 12 | 6 of 27 | 1 | 11 | 34 s |

Both responses were complete, valid against the strict schema, and reported the requested model, tier and reasoning effort. The total at published Standard rates (US$2 input and US$10 output per 1M tokens) was US$0.2235. Before sending, the sender reserved US$1.1735 against a one-off US$5 ceiling Kushagra approved. The invoice was not checked.

## Why Budget at a Glance quotes failed

All 21 refused Budget quotes were `partial`, and none was `not_found`. After whitespace normalization, each quote matches the page text exactly. Each one ends on a table number, and the next stored text is the following row's serial number, such as `15. Revenue Deficit`. Rule 5 of `quote-check/1` refuses a numeric edge followed by another number, because the next number could belong to the quoted figure. So the refusals come from table layout, and the model did not invent the values. The refusal is the intended conservative behaviour, and the checker was left unchanged.

## Decisions taken from the pilot

- The app extractor reuses prompt `r0-theme-en/1`, the strict schema and the request settings above.
- The model is `gpt-6.2-sol` at low reasoning effort. At these sizes a 50-page public report costs about US$0.15, so the US$10 monthly cap covers about 60 such reports.
- A theme with any refused quote is auto-rejected with the reason kept, as in the pilot. Table-heavy documents will lose many proposals to rule 5 until a later prompt or policy version handles table rows.
- Every surviving proposal still needs Kushagra's review. A found quote shows the text is on that page, not that the theme follows from it.
