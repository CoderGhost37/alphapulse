import { FileUp } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { rawContentUrl, SOURCE_LABELS } from '../api/macro'
import {
  useUploadValuations,
  useValuation,
  WINDOW_LABELS,
  type Valuation,
  type ValuationFigure,
  type ValuationUpload,
  type ValuationUploaded,
  type ValuationWindow,
} from '../api/valuation'
import { Input } from '../components/ui/input'
import { Button } from '../components/Button'
import { type Calculation, CalculationDrawer } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { formatIstDate, formatIstDateTime, formatPercent, formatQuantity } from '../lib/format'
import styles from './NiftyValuation.module.css'

const EMPTY_TITLE = 'Upload the Nifty 50 P/E history from niftyindices.com'
const HISTORICAL_DATA = 'https://www.niftyindices.com/reports/historical-data'

/** P/E and P/B to 2 places; the dividend yield is a percent. */
function figureValue(figure: ValuationFigure, value: string | null): string {
  return figure.unit === 'percent' ? formatPercent(value, { decimals: 2 }) : formatQuantity(value, { decimals: 2 })
}

function percentileText(window: ValuationWindow): string {
  return formatQuantity(window.percentile, { decimals: 1 })
}

function medianExpression(figure: ValuationFigure, window: ValuationWindow): string {
  const [first, second] = window.middle
  if (second === undefined) return `the middle of ${window.days} values: ${figureValue(figure, first ?? null)}`
  return `(${figureValue(figure, first ?? null)} + ${figureValue(figure, second)}) ÷ 2`
}

function valuationCalculation(valuation: Valuation, figure: ValuationFigure): Calculation {
  const whole = figure.windows.find((window) => window.key === 'all')
  const file = valuation.latest_file
  const steps = figure.windows.flatMap((window) => {
    const label = WINDOW_LABELS[window.key] ?? window.key
    if (window.missing !== null) {
      return [{ description: `${label}: ${window.missing}`, result: 'Not read' }]
    }
    return [
      {
        description: `${label}: ${window.days} days from ${formatIstDate(window.first)} to ${formatIstDate(window.last)}, ${window.below} lower and ${window.equal} equal, the latest day among them`,
        expression: `(${window.below} + ${window.equal} ÷ 2) ÷ ${window.days} × 100`,
        result: `Percentile ${percentileText(window)}`,
      },
      {
        description: `${label}: median of the ${window.days} days, from a low of ${figureValue(figure, window.low)} to a high of ${figureValue(figure, window.high)}`,
        expression: medianExpression(figure, window),
        result: `Median ${figureValue(figure, window.median)}`,
      },
    ]
  })
  return {
    title: `${valuation.index_code} ${figure.name} against its own history`,
    result: {
      label: `Percentile over the ${whole?.days ?? 0} stored days`,
      value: whole?.percentile ? percentileText(whole) : '–',
    },
    formula:
      'percentile = (days lower + days equal ÷ 2) ÷ days in the window × 100; median = the middle value, or the mean of the two middle values',
    inputs: [
      {
        name: `${figure.name} on ${formatIstDate(figure.day)}`,
        value: figureValue(figure, figure.value),
        source: file ? `${SOURCE_LABELS[valuation.source]}, uploaded as ${file.name} (#${file.id})` : SOURCE_LABELS[valuation.source],
        asOf: figure.day ?? valuation.as_of,
        stale: valuation.stale !== null,
      },
      {
        name: 'Stored days',
        value: String(valuation.stored_days),
        source: `${SOURCE_LABELS[valuation.source]}, from ${formatIstDate(valuation.first_day)}`,
        asOf: valuation.day ?? valuation.as_of,
      },
    ],
    steps,
    references: [
      {
        label: 'niftyindices.com, Reports, Historical Data',
        href: HISTORICAL_DATA,
        detail: 'Downloaded by hand: the site’s terms forbid automated collection, so AlphaPulse never fetches it.',
      },
    ],
  }
}

/** The figure's value, which opens its working. */
function WorkingButton({ valuation, figure, children }: { valuation: Valuation; figure: ValuationFigure; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button
        type="button"
        className={styles.working}
        aria-label={`${valuation.index_code} ${figure.name} ${figureValue(figure, figure.value)}: how was this calculated`}
        onClick={() => setOpen(true)}
      >
        {children}
      </button>
      <CalculationDrawer calculation={valuationCalculation(valuation, figure)} open={open} onClose={() => setOpen(false)} />
    </>
  )
}

function Steps({ steps }: { steps: readonly string[] }) {
  return (
    <ol className={styles.steps}>
      {steps.map((step) => (
        <li key={step}>{step}</li>
      ))}
    </ol>
  )
}

function FigureTile({ valuation, figure }: { valuation: Valuation; figure: ValuationFigure }) {
  return (
    <li className={styles.tile}>
      <h3 className={styles.name}>
        {valuation.index_code} {figure.name}
      </h3>
      {figure.value === null ? (
        <p className={styles.missing}>{figure.missing}</p>
      ) : (
        <>
          <p className={styles.level}>
            <WorkingButton valuation={valuation} figure={figure}>
              <span className="tabular">{figureValue(figure, figure.value)}</span>
            </WorkingButton>
          </p>
          <dl className={styles.windows}>
            {figure.windows.map((window) => (
              <div key={window.key}>
                <dt>{WINDOW_LABELS[window.key] ?? window.key}</dt>
                {window.missing === null ? (
                  <dd>
                    Percentile <span className="tabular">{percentileText(window)}</span>, median{' '}
                    <span className="tabular">{figureValue(figure, window.median)}</span>
                  </dd>
                ) : (
                  <dd className={styles.muted}>Not stored that far back</dd>
                )}
              </div>
            ))}
          </dl>
          <p className={styles.asOf}>
            Day of {formatIstDate(figure.day)} · {SOURCE_LABELS[valuation.source]}
          </p>
        </>
      )}
    </li>
  )
}

function counts(upload: ValuationUpload): string {
  const range = upload.first_day ? `${formatIstDate(upload.first_day)} to ${formatIstDate(upload.last_day)}` : 'no days'
  const rejected = upload.rejected === 1 ? '1 line rejected' : `${upload.rejected} lines rejected`
  return `${range}: ${upload.added} added, ${upload.revised} revised, ${upload.unchanged} unchanged, ${rejected}.`
}

function RejectedLines({ upload }: { upload: ValuationUpload }) {
  if (upload.rejected === 0) return null
  return (
    <details className={styles.rejected}>
      <summary>
        Rejected lines in {upload.file.name}
        {upload.rejected > upload.rejected_lines.length ? `, the first ${upload.rejected_lines.length} of ${upload.rejected}` : ''}
      </summary>
      <ul>
        {upload.rejected_lines.map((line) => (
          <li key={line.line}>
            Line {line.line} {line.reason}: <code>{line.text}</code>
          </li>
        ))}
      </ul>
    </details>
  )
}

type Outcome = { name: string; uploaded: ValuationUploaded } | { name: string; error: string }

function Upload({ latest }: { latest: ValuationUpload | null }) {
  const upload = useUploadValuations()
  const [files, setFiles] = useState<File[]>([])
  const [outcomes, setOutcomes] = useState<Outcome[]>([])
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    const done: Outcome[] = []
    for (const file of files) {
      try {
        done.push({ name: file.name, uploaded: await upload.mutateAsync(file) })
      } catch (error) {
        done.push({ name: file.name, error: error instanceof Error ? error.message : `${file.name} could not be loaded.` })
      }
      setOutcomes([...done])
    }
    setBusy(false)
  }

  return (
    <section className={styles.upload} aria-label="Upload P/E files">
      <form className={styles.form} onSubmit={submit}>
        <label className={styles.field}>
          <span>P/E CSV files</span>
          <Input
            type="file"
            accept=".csv,text/csv"
            multiple
            onChange={(event) => setFiles(Array.from(event.target.files ?? []))}
          />
        </label>
        <Button type="submit" variant="primary" disabled={files.length === 0 || busy}>
          {busy ? 'Uploading…' : 'Upload'}
        </Button>
      </form>
      <p className={styles.hint}>
        One year per file, as downloaded; 1 MiB at most each. Years may overlap: a day already stored with the same values
        is left alone, and a day with other values takes the later file’s. Lines that cannot be read are listed and the rest
        load.
      </p>
      {outcomes.length > 0 && (
        <ul className={styles.outcomes} aria-label="Upload results">
          {outcomes.map((outcome, position) =>
            'error' in outcome ? (
              <li key={`${outcome.name}-${position}`} role="alert" className={styles.error}>
                {outcome.error}
              </li>
            ) : (
              <li key={`${outcome.name}-${position}`}>
                <p className={styles.loaded}>
                  Loaded {outcome.name}, {counts(outcome.uploaded)}
                </p>
                <RejectedLines upload={outcome.uploaded} />
              </li>
            ),
          )}
        </ul>
      )}
      {outcomes.length === 0 && latest && (
        <div className={styles.last}>
          <p className={styles.hint}>
            Last upload {formatIstDateTime(latest.uploaded_at)}:{' '}
            <a href={rawContentUrl(latest.file.id)} target="_blank" rel="noreferrer">
              {latest.file.name}
            </a>
            , {counts(latest)}
          </p>
          <RejectedLines upload={latest} />
        </div>
      )}
    </section>
  )
}

export function NiftyValuationCard() {
  const valuation = useValuation()
  const data = valuation.data
  return (
    <Card
      title="Nifty 50 P/E, P/B and dividend yield"
      description="From the files you download from niftyindices.com, each against its own stored history. AlphaPulse never fetches them: the site’s terms forbid automated collection."
    >
      {valuation.isPending && <p role="status">Loading the Nifty 50 P/E.</p>}
      {valuation.isError && <p role="alert">{valuation.error.message}</p>}
      {data && data.stored_days === 0 && (
        <EmptyState icon={FileUp} title={EMPTY_TITLE}>
          <Steps steps={data.how_to_download} />
        </EmptyState>
      )}
      {data && data.stored_days > 0 && (
        <>
          {data.stale && <p className={styles.stale}>{data.stale}</p>}
          <ul className={styles.tiles} aria-label="Valuation">
            {data.figures.map((figure) => (
              <FigureTile key={figure.figure} valuation={data} figure={figure} />
            ))}
          </ul>
          <p className={styles.hint}>
            {data.stored_days} days stored, {formatIstDate(data.first_day)} to {formatIstDate(data.day)}. The percentile is the
            share of the window’s days with a lower value, ties counting half. Choose a value for its working.
          </p>
          <details className={styles.howTo}>
            <summary>How to download the files</summary>
            <Steps steps={data.how_to_download} />
          </details>
        </>
      )}
      {data && <Upload latest={data.latest_upload} />}
    </Card>
  )
}

/** The Today strip's tile: the P/E against its whole stored history, with P/B and yield beside it. */
export function TodayValuationTile({ tileClass }: { tileClass: string }) {
  const valuation = useValuation()
  const data = valuation.data
  const [pe, pb, dividendYield] = data?.figures ?? []
  const whole = pe?.windows.find((window) => window.key === 'all')
  return (
    <li className={`${tileClass} ${styles.todayTile}`} data-kind="valuation">
      <h3 className={styles.name}>Nifty 50 P/E</h3>
      {valuation.isPending && <p className={styles.asOf}>Loading.</p>}
      {valuation.isError && <p className={styles.missing}>{valuation.error.message}</p>}
      {data && (data.stored_days === 0 || !pe || pe.value === null) && (
        <>
          <p className={styles.missing}>{pe?.missing ?? EMPTY_TITLE}</p>
          <details className={styles.howTo}>
            <summary>Steps</summary>
            <Steps steps={data.how_to_download} />
          </details>
          <Link className={styles.link} to="/market">
            Upload on Market
          </Link>
        </>
      )}
      {data && pe && pe.value !== null && (
        <>
          <p className={styles.todayLevel}>
            <WorkingButton valuation={data} figure={pe}>
              <span className="tabular">{figureValue(pe, pe.value)}</span>
            </WorkingButton>
          </p>
          {whole && whole.missing === null && (
            <p className={styles.todayStat}>
              Percentile <span className="tabular">{percentileText(whole)}</span> of {whole.days} days, median{' '}
              <span className="tabular">{figureValue(pe, whole.median)}</span>
            </p>
          )}
          <p className={styles.todayLine}>
            {[pb, dividendYield].map((figure) =>
              figure && figure.value !== null ? (
                <span key={figure.figure} className={styles.beside}>
                  {figure.name}{' '}
                  <WorkingButton valuation={data} figure={figure}>
                    <span className="tabular">{figureValue(figure, figure.value)}</span>
                  </WorkingButton>
                </span>
              ) : null,
            )}
          </p>
          <p className={styles.asOf}>
            Day of {formatIstDate(pe.day)} · {SOURCE_LABELS[data.source]}
          </p>
          {data.stale && <p className={styles.stale}>Stale: {data.stale}</p>}
        </>
      )}
    </li>
  )
}
