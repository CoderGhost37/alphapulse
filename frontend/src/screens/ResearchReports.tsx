import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { useQuoteCheck, type SourceDocument } from '../api/documents'
import {
  useAddReport,
  useDeleteReport,
  useDocumentSearch,
  useEditReport,
  useReports,
  type Consensus,
  type EstimateMetric,
  type Report,
  type ReportCitation,
  type ReportInput,
  type ReportRating,
} from '../api/reports'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Textarea } from '../components/ui/textarea'
import { Button } from '../components/Button'
import { Change } from '../components/Change'
import { formatCrore, formatInr, formatIstDate } from '../lib/format'
import styles from './ResearchReports.module.css'

const RATINGS: Record<ReportRating, string> = {
  buy: 'Buy',
  add: 'Add or accumulate',
  hold: 'Hold or neutral',
  reduce: 'Reduce',
  sell: 'Sell',
  not_rated: 'Not rated',
}
const METRICS: Record<EstimateMetric, { name: string; unit: string }> = {
  revenue: { name: 'Revenue', unit: '₹ crore' },
  ebitda: { name: 'EBITDA', unit: '₹ crore' },
  pat: { name: 'PAT', unit: '₹ crore' },
  eps: { name: 'EPS', unit: '₹ per share' },
}
const METRIC_ORDER = Object.keys(METRICS) as EstimateMetric[]

function fiscalLabel(year: number): string {
  return `FY${String(year % 100).padStart(2, '0')}`
}

/** Research reports on one company and the consensus of the current ones, in the candidate sheet, where they are added, edited and deleted. */
export function ResearchReports({ isin }: { isin: string }) {
  const reports = useReports(isin)
  const [form, setForm] = useState<{ editing: Report | null } | null>(null)
  const remove = useDeleteReport(isin)
  const busy = remove.isPending || form !== null

  return (
    <section className={styles.section} aria-label="Research reports">
      <h4 className={styles.subhead}>Research reports</h4>
      {reports.isPending && <p className={styles.hint}>Loading the reports.</p>}
      {reports.isError && (
        <p role="alert" className={styles.error}>
          {reports.error.message}
        </p>
      )}
      {reports.data && (
        <>
          <ReportsConsensus
            consensus={reports.data}
            actions={(report) => (
              <>
                <Button variant="ghost" disabled={busy} onClick={() => setForm({ editing: report })}>
                  Edit
                </Button>
                <Button
                  variant="ghost"
                  disabled={busy}
                  onClick={() => {
                    if (window.confirm(`Delete the ${report.broker} report of ${formatIstDate(report.report_date)}?`)) {
                      remove.mutate(report.document.id)
                    }
                  }}
                >
                  Delete
                </Button>
              </>
            )}
          />
          {remove.isError && (
            <p role="alert" className={styles.error}>
              {remove.error.message}
            </p>
          )}
          {form === null ? (
            <div className={styles.actions}>
              <Button onClick={() => setForm({ editing: null })}>Add report</Button>
            </div>
          ) : (
            <ReportForm
              key={form.editing?.id ?? 'new'}
              isin={isin}
              editing={form.editing}
              today={reports.data.today}
              onDone={() => setForm(null)}
            />
          )}
        </>
      )}
    </section>
  )
}

/**
 * The consensus of the current reports and every report newest first, stale ones greyed. Read only unless
 * `actions` gives each report its buttons. Shared by the candidate sheet and the Dossier.
 */
export function ReportsConsensus({
  consensus,
  actions,
}: {
  consensus: Consensus
  actions?: (report: Report) => ReactNode
}) {
  return (
    <>
      <p className={styles.hint}>
        A consensus of the reports you uploaded only, not of every broker covering the company. Each figure keeps the
        quote that was checked on its PDF page.
      </p>
      <Summary consensus={consensus} />
      {consensus.reports.length === 0 ? (
        <p className={styles.hint}>No report on this company yet.</p>
      ) : (
        <ol className={styles.reports} aria-label="Reports, newest first">
          {consensus.reports.map((report) => (
            <ReportItem key={report.id} report={report} actions={actions?.(report)} />
          ))}
        </ol>
      )}
    </>
  )
}

function Summary({ consensus }: { consensus: Consensus }) {
  const { summary, close } = consensus
  const ratings = summary.ratings.filter((row) => row.count > 0)
  return (
    <dl className={styles.facts} aria-label="Consensus">
      <dt>Current reports</dt>
      <dd>
        {summary.current} of {consensus.reports.length}. Reports dated before {formatIstDate(consensus.current_from)} are
        stale and left out.
      </dd>
      <dt>Ratings</dt>
      <dd>
        {ratings.length === 0
          ? 'No current report.'
          : ratings.map((row) => `${RATINGS[row.rating]} ${row.count}`).join(', ')}
      </dd>
      <dt>Median target</dt>
      <dd>
        {summary.median_target === null ? (
          'No current report has a target.'
        ) : (
          <>
            <span className="tabular">{formatInr(summary.median_target)}</span> from {summary.with_target}{' '}
            {summary.with_target === 1 ? 'report' : 'reports'}
            {summary.upside !== null && (
              <>
                , <Change kind="percent" value={summary.upside} /> to target
              </>
            )}
          </>
        )}
      </dd>
      <dt>Latest close</dt>
      <dd>
        {close === null ? (
          'No stored close, so no upside.'
        ) : (
          <>
            <span className="tabular">{formatInr(close.price)}</span> on {formatIstDate(close.day)}
          </>
        )}
      </dd>
    </dl>
  )
}

function ReportItem({ report, actions }: { report: Report; actions?: ReactNode }) {
  return (
    <li className={report.stale ? `${styles.report} ${styles.stale}` : styles.report}>
      <p className={styles.reportHead}>
        <span className={styles.broker}>{report.broker}</span>
        <span>{formatIstDate(report.report_date)}</span>
        {report.stale && <span className={styles.badge}>Stale, over 6 months old</span>}
      </p>
      <p className={styles.line}>
        <span>
          {RATINGS[report.rating]} <span className={styles.muted}>(“{report.rating_text}”)</span>
        </span>
        <Cited citation={report.rating_citation} documentId={report.document.id} />
      </p>
      <p className={styles.line}>
        {report.target_price === null ? (
          <span className={styles.muted}>No target price.</span>
        ) : (
          <>
            <span>
              Target <span className="tabular">{formatInr(report.target_price)}</span>
              {report.horizon_months !== null && ` in ${report.horizon_months} months`}
              {report.upside !== null && (
                <>
                  , <Change kind="percent" value={report.upside} />
                </>
              )}
            </span>
            {report.target_citation && <Cited citation={report.target_citation} documentId={report.document.id} />}
          </>
        )}
      </p>
      <Estimates report={report} />
      <p className={styles.source}>
        From “{report.document.title}”, {report.document.publisher}.
      </p>
      {actions && <div className={styles.actions}>{actions}</div>}
    </li>
  )
}

function Cited({ citation, documentId }: { citation: ReportCitation; documentId: number }) {
  return (
    <Link
      className={styles.cite}
      to={`/sources?document=${documentId}&page=${citation.page_number}`}
      title={`“${citation.quote}”, checked with ${citation.policy}`}
    >
      p. {citation.page_number}
    </Link>
  )
}

function Estimates({ report }: { report: Report }) {
  if (report.estimates.length === 0) return <p className={styles.muted}>No estimates entered.</p>
  const years = [...new Set(report.estimates.map((estimate) => estimate.fiscal_year))].sort((a, b) => a - b)
  const metrics = METRIC_ORDER.filter((metric) => report.estimates.some((estimate) => estimate.metric === metric))
  const value = (year: number, metric: EstimateMetric) =>
    report.estimates.find((estimate) => estimate.fiscal_year === year && estimate.metric === metric)
  const caption = `Estimates by fiscal year, ${report.broker}`
  return (
    // Three or more years can be wider than a phone, so the table scrolls inside its own box.
    <div className={styles.scroll} role="region" aria-label={caption} tabIndex={0}>
      <table className={styles.estimates}>
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Estimate</th>
            {years.map((year) => (
              <th key={year} scope="col" className={styles.number}>
                {fiscalLabel(year)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {metrics.map((metric) => (
            <tr key={metric}>
              <th scope="row">{METRICS[metric].name}</th>
              {years.map((year) => {
                const found = value(year, metric)
                return (
                  <td key={year} className={`${styles.number} tabular`}>
                    {found === undefined ? '–' : found.unit === 'rupees' ? formatInr(found.value) : formatCrore(found.value)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

interface CitationDraft {
  page: string
  quote: string
}

interface EstimateDraft {
  key: number
  year: number
  metric: EstimateMetric
  value: string
  citation: CitationDraft
}

interface Draft {
  broker: string
  reportDate: string
  word: string
  bucket: ReportRating | ''
  rating: CitationDraft
  price: string
  horizon: string
  target: CitationDraft
  estimates: EstimateDraft[]
}

function citationDraft(citation: ReportCitation | null): CitationDraft {
  return citation ? { page: String(citation.page_number), quote: citation.quote } : { page: '', quote: '' }
}

function draftOf(report: Report | null): Draft {
  if (report === null) {
    return {
      broker: '',
      reportDate: '',
      word: '',
      bucket: '',
      rating: citationDraft(null),
      price: '',
      horizon: '',
      target: citationDraft(null),
      estimates: [],
    }
  }
  return {
    broker: report.broker,
    reportDate: report.report_date,
    word: report.rating_text,
    bucket: report.rating,
    rating: citationDraft(report.rating_citation),
    price: report.target_price ?? '',
    horizon: report.horizon_months === null ? '' : String(report.horizon_months),
    target: citationDraft(report.target_citation),
    estimates: report.estimates.map((estimate, index) => ({
      key: index,
      year: estimate.fiscal_year,
      metric: estimate.metric,
      value: estimate.value,
      citation: citationDraft(estimate.citation),
    })),
  }
}

/** The figures that lack a page or a quote, named for a refusal. */
function uncited(draft: Draft): string[] {
  const lacking = (citation: CitationDraft) => !/^[1-9]\d*$/.test(citation.page) || citation.quote.trim() === ''
  return [
    ...(lacking(draft.rating) ? ['the rating'] : []),
    ...(draft.price.trim() && lacking(draft.target) ? ['the target price'] : []),
    ...draft.estimates
      .filter((estimate) => lacking(estimate.citation))
      .map((estimate) => `${fiscalLabel(estimate.year)} ${METRICS[estimate.metric].name}`),
  ]
}

const DECIMAL = /^-?\d+(\.\d+)?$/

/** What is typed in a form a number field cannot take, in words, or null when all are numbers. */
function unreadable(draft: Draft): string | null {
  const price = draft.price.trim()
  const horizon = draft.horizon.trim()
  if (price && !/^\d+(\.\d+)?$/.test(price)) {
    return 'Type the target price as rupees without commas, such as 1450.50.'
  }
  if (horizon && !price) return 'A horizon belongs to a target price. Type the price or clear the horizon.'
  if (horizon && !/^\d+$/.test(horizon)) return 'Type the horizon as whole months, such as 12.'
  const bad = draft.estimates.filter((estimate) => !DECIMAL.test(estimate.value.trim()))
  if (bad.length > 0) {
    const names = bad.map((estimate) => `${fiscalLabel(estimate.year)} ${METRICS[estimate.metric].name}`)
    return `Type ${names.join(', ')} as a number without commas, such as 12450.5.`
  }
  return null
}

function inputOf(draft: Draft, parseId: number): ReportInput {
  const cite = (citation: CitationDraft) => ({
    parse_id: parseId,
    page_number: Number(citation.page),
    quote: citation.quote,
  })
  const price = draft.price.trim()
  return {
    broker: draft.broker,
    report_date: draft.reportDate,
    rating: { word: draft.word, bucket: draft.bucket === '' ? null : draft.bucket, citation: cite(draft.rating) },
    target: price
      ? { price, horizon_months: draft.horizon.trim() ? Number(draft.horizon) : null, citation: cite(draft.target) }
      : null,
    estimates: draft.estimates.map((estimate) => ({
      fiscal_year: estimate.year,
      metric: estimate.metric,
      value: estimate.value.trim(),
      citation: cite(estimate.citation),
    })),
  }
}

/** The fiscal year that ends in March of the year after `today`'s, or this year before April. */
function currentFiscalYear(today: string): number {
  const [year, month] = today.split('-').map(Number) as [number, number]
  return month >= 4 ? year + 1 : year
}

function ReportForm({
  isin,
  editing,
  today,
  onDone,
}: {
  isin: string
  editing: Report | null
  today: string
  onDone: () => void
}) {
  const add = useAddReport(isin)
  const edit = useEditReport(isin)
  const save = editing ? edit : add
  const [document, setDocument] = useState<{ id: number; parseId: number; title: string } | null>(
    editing
      ? { id: editing.document.id, parseId: editing.rating_citation.parse_id, title: editing.document.title }
      : null,
  )
  const [draft, setDraft] = useState<Draft>(() => draftOf(editing))
  const [refused, setRefused] = useState<string | null>(null)
  const [nextKey, setNextKey] = useState(draft.estimates.length)
  const first = currentFiscalYear(today)
  const years = [...new Set([first - 1, first, first + 1, first + 2, first + 3, ...draft.estimates.map((e) => e.year)])]
  years.sort((a, b) => a - b)

  function choose(found: SourceDocument) {
    setDocument({ id: found.id, parseId: found.parse.id, title: found.title })
    setDraft((current) => ({
      ...current,
      broker: current.broker || found.publisher,
      reportDate: current.reportDate || (found.published_on ?? ''),
    }))
  }

  function addEstimate() {
    const last = draft.estimates.at(-1)
    setDraft({
      ...draft,
      estimates: [
        ...draft.estimates,
        {
          key: nextKey,
          year: last ? last.year : first + 1,
          metric: last ? last.metric : 'revenue',
          value: '',
          // A table row's quote often covers every year, so the last one is copied.
          citation: last ? { ...last.citation } : { page: '', quote: '' },
        },
      ],
    })
    setNextKey(nextKey + 1)
  }

  function setEstimate(key: number, change: Partial<EstimateDraft>) {
    setDraft({
      ...draft,
      estimates: draft.estimates.map((estimate) => (estimate.key === key ? { ...estimate, ...change } : estimate)),
    })
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (document === null) {
      setRefused('Choose the document the report is.')
      return
    }
    const lacking = uncited(draft)
    if (lacking.length > 0) {
      setRefused(`Give a PDF page and a quote for ${lacking.join(', ')}.`)
      return
    }
    const wrong = unreadable(draft)
    if (wrong !== null) {
      setRefused(wrong)
      return
    }
    setRefused(null)
    save.mutate({ documentId: document.id, report: inputOf(draft, document.parseId) }, { onSuccess: onDone })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label={editing ? 'Edit report' : 'Add report'}>
      <h5 className={styles.formHead}>{editing ? 'Edit report' : 'Add report'}</h5>
      {document === null ? (
        <DocumentPicker onChoose={choose} />
      ) : (
        <p className={styles.chosen}>
          <span>
            Document: <strong>{document.title}</strong>
          </span>
          {!editing && (
            <Button variant="ghost" onClick={() => setDocument(null)}>
              Change
            </Button>
          )}
        </p>
      )}
      {document !== null && (
        <>
          <div className={styles.row}>
            <TextField label="Broker" value={draft.broker} onChange={(broker) => setDraft({ ...draft, broker })} wide />
            <label className={styles.field}>
              <span>Report date</span>
              <Input
                type="date"
                required
                max={today}
                value={draft.reportDate}
                onChange={(event) => setDraft({ ...draft, reportDate: event.target.value })}
              />
            </label>
          </div>
          <fieldset className={styles.figure}>
            <legend>Rating</legend>
            <div className={styles.row}>
              <TextField
                label="Broker’s word"
                value={draft.word}
                onChange={(word) => setDraft({ ...draft, word })}
                hint="As the report writes it, such as BUY or Outperform. Outperform and Overweight read as buy; choose the bucket where the broker’s scale differs."
              />
              <label className={styles.field}>
                <span>Bucket</span>
                <NativeSelect
                  value={draft.bucket}
                  onChange={(event) => setDraft({ ...draft, bucket: event.target.value as ReportRating | '' })}
                >
                  <option value="">From the word</option>
                  {Object.entries(RATINGS).map(([value, name]) => (
                    <option key={value} value={value}>
                      {name}
                    </option>
                  ))}
                </NativeSelect>
              </label>
            </div>
            <CitationFields
              documentId={document.id}
              parseId={document.parseId}
              value={draft.rating}
              onChange={(rating) => setDraft({ ...draft, rating })}
            />
          </fieldset>
          <fieldset className={styles.figure}>
            <legend>Target price</legend>
            <div className={styles.row}>
              <TextField
                label="Price, ₹ per share"
                value={draft.price}
                inputMode="decimal"
                onChange={(price) => setDraft({ ...draft, price })}
                hint="Leave blank when the report has none."
              />
              <TextField
                label="Horizon, months"
                value={draft.horizon}
                inputMode="numeric"
                onChange={(horizon) => setDraft({ ...draft, horizon })}
              />
            </div>
            {draft.price.trim() !== '' && (
              <CitationFields
                documentId={document.id}
                parseId={document.parseId}
                value={draft.target}
                onChange={(target) => setDraft({ ...draft, target })}
              />
            )}
          </fieldset>
          {draft.estimates.map((estimate) => (
            <fieldset key={estimate.key} className={styles.figure}>
              <legend>
                {fiscalLabel(estimate.year)} {METRICS[estimate.metric].name}
              </legend>
              <div className={styles.row}>
                <label className={styles.field}>
                  <span>Fiscal year</span>
                  <NativeSelect
                    value={estimate.year}
                    onChange={(event) => setEstimate(estimate.key, { year: Number(event.target.value) })}
                  >
                    {years.map((year) => (
                      <option key={year} value={year}>
                        {fiscalLabel(year)}
                      </option>
                    ))}
                  </NativeSelect>
                </label>
                <label className={styles.field}>
                  <span>Estimate</span>
                  <NativeSelect
                    value={estimate.metric}
                    onChange={(event) => setEstimate(estimate.key, { metric: event.target.value as EstimateMetric })}
                  >
                    {METRIC_ORDER.map((metric) => (
                      <option key={metric} value={metric}>
                        {METRICS[metric].name}
                      </option>
                    ))}
                  </NativeSelect>
                </label>
                <TextField
                  label={`Value, ${METRICS[estimate.metric].unit}`}
                  value={estimate.value}
                  inputMode="decimal"
                  onChange={(value) => setEstimate(estimate.key, { value })}
                />
              </div>
              <CitationFields
                documentId={document.id}
                parseId={document.parseId}
                value={estimate.citation}
                onChange={(citation) => setEstimate(estimate.key, { citation })}
              />
              <div className={styles.actions}>
                <Button
                  variant="ghost"
                  onClick={() =>
                    setDraft({ ...draft, estimates: draft.estimates.filter((other) => other.key !== estimate.key) })
                  }
                >
                  Remove this estimate
                </Button>
              </div>
            </fieldset>
          ))}
          <div className={styles.actions}>
            <Button onClick={addEstimate}>Add estimate</Button>
          </div>
        </>
      )}
      <div className={styles.actions}>
        {document !== null && (
          <Button type="submit" variant="primary" disabled={save.isPending}>
            {save.isPending ? 'Saving…' : 'Save report'}
          </Button>
        )}
        <Button onClick={onDone}>Cancel</Button>
      </div>
      <p className={styles.hint}>
        Each quote is checked again when you save. The report is kept only when every quote is found on its page.
      </p>
      {refused && (
        <p role="alert" className={styles.error}>
          {refused}
        </p>
      )}
      {save.isError && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}

function TextField({
  label,
  value,
  onChange,
  hint,
  wide,
  inputMode,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  hint?: string
  wide?: boolean
  inputMode?: 'decimal' | 'numeric'
}) {
  const id = useId()
  return (
    <div className={wide ? `${styles.field} ${styles.wide}` : styles.field}>
      <label htmlFor={id}>{label}</label>
      <Input
        id={id}
        value={value}
        inputMode={inputMode}
        aria-describedby={hint ? `${id}-hint` : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      {hint && (
        <span id={`${id}-hint`} className={styles.fieldHint}>
          {hint}
        </span>
      )}
    </div>
  )
}

function DocumentPicker({ onChoose }: { onChoose: (document: SourceDocument) => void }) {
  const [search, setSearch] = useState('')
  const found = useDocumentSearch(search)
  const id = useId()
  return (
    <div className={styles.picker}>
      <label htmlFor={id} className={styles.label}>
        Find the document by title or publisher
      </label>
      <Input id={id} type="search" value={search} onChange={(event) => setSearch(event.target.value)} />
      <p className={styles.hint}>
        Upload the PDF in <Link to="/sources">Sources</Link> first. Broker reports stay on this server and are never
        sent to OpenAI.
      </p>
      {found.isError && (
        <p role="alert" className={styles.error}>
          {found.error.message}
        </p>
      )}
      {found.data && found.data.length === 0 && <p className={styles.hint}>No stored document matches.</p>}
      {found.data && found.data.length > 0 && (
        <ul className={styles.documents} aria-label="Matching documents">
          {found.data.map((document) => (
            <li key={document.id}>
              <button type="button" className={styles.pick} onClick={() => onChoose(document)}>
                <span className={styles.pickTitle}>{document.title}</span>
                <span className={styles.muted}>
                  {document.publisher}
                  {document.published_on && `, ${formatIstDate(document.published_on)}`}, {document.parse.page_count}{' '}
                  {document.parse.page_count === 1 ? 'page' : 'pages'}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function CitationFields({
  documentId,
  parseId,
  value,
  onChange,
}: {
  documentId: number
  parseId: number
  value: CitationDraft
  onChange: (value: CitationDraft) => void
}) {
  const check = useQuoteCheck()
  const id = useId()
  const page = /^[1-9]\d*$/.test(value.page) ? Number(value.page) : null
  const sent = check.variables
  // An answer shows only beside the page and exact text it was sent for.
  const current = sent !== undefined && sent.number === page && sent.quote === value.quote
  const pending = current && check.isPending

  return (
    <div className={styles.citation}>
      <div className={styles.row}>
        <label className={`${styles.field} ${styles.page}`}>
          <span>PDF page</span>
          <Input
            inputMode="numeric"
            value={value.page}
            onChange={(event) => onChange({ ...value, page: event.target.value })}
          />
        </label>
        <div className={`${styles.field} ${styles.wide}`}>
          <label htmlFor={id}>Quote</label>
          <Textarea id={id} rows={2} value={value.quote} onChange={(event) => onChange({ ...value, quote: event.target.value })} />
        </div>
      </div>
      <div className={styles.actions}>
        <Button
          disabled={page === null || value.quote.trim() === '' || pending}
          onClick={() => page !== null && check.mutate({ documentId, parseId, number: page, quote: value.quote })}
        >
          {pending ? 'Checking…' : 'Check quote'}
        </Button>
        <Link className={styles.cite} to={`/sources?document=${documentId}&page=${page ?? 1}`} target="_blank">
          Open the page in Sources
        </Link>
      </div>
      {current && check.isError && (
        <p role="alert" className={styles.error}>
          {check.error.message}
        </p>
      )}
      {current && check.data && (
        <p role="status" className={check.data.result.status === 'found' ? styles.found : styles.error}>
          {check.data.result.status === 'found'
            ? `Found on PDF page ${check.data.number}.`
            : `Could not verify on PDF page ${check.data.number}. ${check.data.result.message}`}
        </p>
      )}
    </div>
  )
}
