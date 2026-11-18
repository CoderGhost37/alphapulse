import { Lightbulb } from 'lucide-react'
import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router'
import { useDocuments, type SourceDocument } from '../api/documents'
import {
  useAddEvidence,
  useCorrectTheme,
  useCreateTheme,
  useRemoveEvidence,
  useRemoveExposure,
  useReviewTheme,
  useSetExposure,
  useSetThemeStatus,
  useTailwind,
  useTheme,
  useThemes,
  type Evidence,
  type Exposure,
  type SectorTailwind,
  type Theme,
  type ThemeDetail,
  type ThemeDetails,
} from '../api/themes'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { StoredExcerpt } from '../components/StoredExcerpt'
import { formatIstDate, formatIstDateTime, formatScore } from '../lib/format'
import styles from './ThemesScreen.module.css'

type Geography = ThemeDetails['geography']
type Driver = ThemeDetails['driver']
type Direction = ThemeDetails['direction']
type Horizon = ThemeDetails['horizon']
type Stage = ThemeDetails['stage']

const GEOGRAPHY: Record<Geography, string> = { global: 'Global', india: 'India' }
const DRIVER: Record<Driver, string> = {
  rates: 'Rates',
  inflation: 'Inflation',
  growth: 'Growth',
  commodity: 'Commodity',
  currency: 'Currency',
  trade: 'Trade',
  fiscal: 'Fiscal',
  regulation: 'Regulation',
  geopolitics: 'Geopolitics',
  weather: 'Weather',
}
const DIRECTION: Record<Direction, string> = { up: 'Up', down: 'Down' }
const HORIZON: Record<Horizon, string> = {
  under_6_months: 'Under 6 months',
  '6_to_18_months': '6 to 18 months',
  over_18_months: 'Over 18 months',
}
const STAGE: Record<Stage, string> = {
  emerging: 'Emerging',
  underway: 'Underway',
  mature: 'Mature',
  fading: 'Fading',
}
const STRENGTHS = [2, 1, 0, -1, -2] as const
const EXPOSURES = [2, 1, -1, -2] as const
const STRENGTH_HINT: Record<(typeof STRENGTHS)[number], string> = {
  2: 'holds strongly',
  1: 'holds',
  0: 'no view',
  '-1': 'evidence points the other way',
  '-2': 'evidence points strongly the other way',
}

const BLANK: ThemeDetails = {
  title: '',
  geography: 'india',
  driver: 'growth',
  direction: 'up',
  horizon: '6_to_18_months',
  stage: 'emerging',
}

function positive(value: string | null): number | null {
  if (value === null || !/^[1-9]\d*$/.test(value)) return null
  return Number(value)
}

function labels(theme: ThemeDetails): string {
  return `${DRIVER[theme.driver]} · ${GEOGRAPHY[theme.geography]} · ${DIRECTION[theme.direction]}`
}

/** The day after an ISO date, as an ISO date. */
function dayAfter(day: string): string {
  const next = new Date(`${day}T00:00:00Z`)
  next.setUTCDate(next.getUTCDate() + 1)
  return next.toISOString().slice(0, 10)
}

function strengthOption(value: number): string {
  return `${formatScore(String(value))}, ${STRENGTH_HINT[value as (typeof STRENGTHS)[number]]}`
}

export function ThemesScreen() {
  const [params, setParams] = useSearchParams()
  const themeId = positive(params.get('theme'))

  function open(id: number) {
    setParams({ theme: String(id) })
  }

  return (
    <Page>
      <PageHeader
        title="Themes"
        description="Macro drivers you enter, each backed by a quote checked on a stored page. A strength counts in full until its review-by day, then at half until you review it again."
      />
      <NewTheme onCreated={open} />
      <ThemeList selectedId={themeId} onOpen={open} />
      {themeId !== null && <ThemeView key={themeId} themeId={themeId} />}
      <TailwindCard />
    </Page>
  )
}

function ReviewBadge({ theme }: { theme: Theme }) {
  switch (theme.review_state) {
    case 'current':
      return null
    case 'overdue':
      return <StatusBadge status="stale" label="Review overdue" />
    case 'retired':
      return <StatusBadge status="estimated" label="Retired" />
    default: {
      const unknown: never = theme.review_state
      return unknown
    }
  }
}

function Counted({ theme }: { theme: Theme }) {
  const set = formatScore(String(theme.strength))
  const counted = formatScore(theme.counted_strength)
  return (
    <span>
      {counted}
      {counted !== set && <span className={styles.hint}>set {set}</span>}
    </span>
  )
}

function ThemeList({ selectedId, onOpen }: { selectedId: number | null; onOpen: (themeId: number) => void }) {
  const themes = useThemes()
  const columns: readonly Column<Theme>[] = [
    {
      id: 'theme',
      header: 'Theme',
      cell: (theme) => (
        <span className={styles.titleCell}>
          <span className={styles.title}>{theme.title}</span>
          <span className={styles.hint}>{labels(theme)}</span>
        </span>
      ),
    },
    { id: 'horizon', header: 'Horizon', cell: (theme) => HORIZON[theme.horizon] },
    { id: 'stage', header: 'Stage', cell: (theme) => STAGE[theme.stage] },
    { id: 'strength', header: 'Counts as', numeric: true, cell: (theme) => <Counted theme={theme} /> },
    {
      id: 'review',
      header: 'Review by',
      cell: (theme) => (
        <span className={styles.titleCell}>
          {formatIstDate(theme.review_by)}
          <ReviewBadge theme={theme} />
        </span>
      ),
    },
    { id: 'evidence', header: 'Quotes', numeric: true, cell: (theme) => theme.evidence_count },
    {
      id: 'open',
      header: 'Open',
      cell: (theme) => (
        <Button aria-pressed={theme.id === selectedId} onClick={() => onOpen(theme.id)}>
          Open <span className="sr-only">{theme.title}</span>
        </Button>
      ),
    },
  ]

  return (
    <Card title="All themes" description="Active themes first, then by title.">
      {themes.isPending && <p role="status">Loading the themes.</p>}
      {themes.isError && (
        <p role="alert" className={styles.error}>
          {themes.error.message}
        </p>
      )}
      {themes.data && (
        <DataTable
          caption="Themes"
          columns={columns}
          rows={themes.data.themes}
          rowKey={(theme) => String(theme.id)}
          empty={
            <EmptyState icon={Lightbulb} title="No themes yet" compact>
              <p>Enter one above, with a quote from a document in Sources.</p>
            </EmptyState>
          }
        />
      )}
    </Card>
  )
}

function Select<Value extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: Value
  options: Record<Value, string>
  onChange: (value: Value) => void
}) {
  return (
    <label className={styles.field}>
      <span>{label}</span>
      <select value={value} onChange={(event) => onChange(event.target.value as Value)}>
        {(Object.entries(options) as [Value, string][]).map(([key, text]) => (
          <option key={key} value={key}>
            {text}
          </option>
        ))}
      </select>
    </label>
  )
}

function DetailsFields({ value, onChange }: { value: ThemeDetails; onChange: (value: ThemeDetails) => void }) {
  return (
    <>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Title</span>
        <input
          type="text"
          maxLength={200}
          value={value.title}
          onChange={(event) => onChange({ ...value, title: event.target.value })}
        />
      </label>
      <Select label="Driver" value={value.driver} options={DRIVER} onChange={(driver) => onChange({ ...value, driver })} />
      <Select
        label="Geography"
        value={value.geography}
        options={GEOGRAPHY}
        onChange={(geography) => onChange({ ...value, geography })}
      />
      <Select
        label="Direction"
        value={value.direction}
        options={DIRECTION}
        onChange={(direction) => onChange({ ...value, direction })}
      />
      <Select label="Horizon" value={value.horizon} options={HORIZON} onChange={(horizon) => onChange({ ...value, horizon })} />
      <Select label="Stage" value={value.stage} options={STAGE} onChange={(stage) => onChange({ ...value, stage })} />
    </>
  )
}

function ReviewFields({
  strength,
  reviewBy,
  onStrength,
  onReviewBy,
}: {
  strength: number
  reviewBy: string
  onStrength: (value: number) => void
  onReviewBy: (value: string) => void
}) {
  const id = useId()
  // The API's IST day, so the earliest choice matches what it accepts.
  const today = useThemes().data?.today
  return (
    <>
      <label className={styles.field}>
        <span>Strength</span>
        <select value={strength} onChange={(event) => onStrength(Number(event.target.value))}>
          {STRENGTHS.map((value) => (
            <option key={value} value={value}>
              {strengthOption(value)}
            </option>
          ))}
        </select>
      </label>
      <div className={styles.field}>
        <label htmlFor={id}>Review by (optional)</label>
        <input
          id={id}
          type="date"
          value={reviewBy}
          min={today === undefined ? undefined : dayAfter(today)}
          aria-describedby={`${id}-hint`}
          onChange={(event) => onReviewBy(event.target.value)}
        />
        <span id={`${id}-hint`} className={styles.hint}>
          A day after today in India. Left empty, three months from today.
        </span>
      </div>
    </>
  )
}

interface Citation {
  documentId: number | null
  page: string
  quote: string
}

const NO_CITATION: Citation = { documentId: null, page: '1', quote: '' }

function citationReady(citation: Citation): boolean {
  return citation.documentId !== null && positive(citation.page) !== null && citation.quote.trim() !== ''
}

function CitationFields({
  documents,
  value,
  onChange,
}: {
  documents: readonly SourceDocument[]
  value: Citation
  onChange: (value: Citation) => void
}) {
  const id = useId()
  const document = documents.find((candidate) => candidate.id === value.documentId)
  return (
    <>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Document</span>
        <select
          value={value.documentId ?? ''}
          onChange={(event) =>
            onChange({ ...value, documentId: event.target.value === '' ? null : Number(event.target.value), page: '1' })
          }
        >
          <option value="">Choose a document</option>
          {documents.map((candidate) => (
            <option key={candidate.id} value={candidate.id}>
              {candidate.title} ({candidate.publisher})
            </option>
          ))}
        </select>
      </label>
      <label className={styles.field}>
        <span>PDF page</span>
        <input
          type="number"
          min={1}
          max={document?.parse.page_count}
          value={value.page}
          onChange={(event) => onChange({ ...value, page: event.target.value })}
        />
      </label>
      <label className={`${styles.field} ${styles.full}`}>
        <span>Quote</span>
        <textarea
          rows={3}
          value={value.quote}
          aria-describedby={`${id}-hint`}
          onChange={(event) => onChange({ ...value, quote: event.target.value })}
        />
      </label>
      <p id={`${id}-hint`} className={`${styles.hint} ${styles.full}`}>
        Copy it from the page text in Sources. It is kept only if it is on that stored page as whole words and numbers,
        where only spaces and line breaks may differ.
      </p>
    </>
  )
}

/** Every document in the library, so any of them can be cited. */
function useLibrary(): readonly SourceDocument[] {
  const library = useDocuments()
  const { hasNextPage, isFetchingNextPage, isError, fetchNextPage } = library
  useEffect(() => {
    if (hasNextPage && !isFetchingNextPage && !isError) void fetchNextPage()
  }, [hasNextPage, isFetchingNextPage, isError, fetchNextPage])
  return library.data?.pages.flatMap((page) => page.documents) ?? []
}

function citationOf(documents: readonly SourceDocument[], citation: Citation) {
  const document = documents.find((candidate) => candidate.id === citation.documentId)
  const page = positive(citation.page)
  if (document === undefined || page === null) return null
  return { parse_id: document.parse.id, page_number: page, quote: citation.quote }
}

function NewTheme({ onCreated }: { onCreated: (themeId: number) => void }) {
  const create = useCreateTheme()
  const documents = useLibrary()
  const [details, setDetails] = useState(BLANK)
  const [strength, setStrength] = useState(1)
  const [reviewBy, setReviewBy] = useState('')
  const [citation, setCitation] = useState(NO_CITATION)
  const evidence = citationOf(documents, citation)
  const ready = details.title.trim() !== '' && citationReady(citation) && evidence !== null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready || evidence === null) return
    create.mutate(
      { details, strength, review_by: reviewBy || null, evidence },
      {
        onSuccess: (saved) => {
          setDetails(BLANK)
          setStrength(1)
          setReviewBy('')
          setCitation(NO_CITATION)
          onCreated(saved.theme.id)
        },
      },
    )
  }

  return (
    <Card title="Enter a theme" description="One macro driver with a direction, and the quote that backs it.">
      <form className={styles.form} onSubmit={submit} aria-label="Enter a theme">
        <DetailsFields value={details} onChange={setDetails} />
        <ReviewFields strength={strength} reviewBy={reviewBy} onStrength={setStrength} onReviewBy={setReviewBy} />
        <CitationFields documents={documents} value={citation} onChange={setCitation} />
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={!ready || create.isPending}>
            {create.isPending ? 'Saving…' : 'Save theme'}
          </Button>
        </div>
        {create.isError && (
          <p role="alert" className={`${styles.error} ${styles.full}`}>
            {create.error.message}
          </p>
        )}
      </form>
    </Card>
  )
}

function ThemeView({ themeId }: { themeId: number }) {
  const found = useTheme(themeId)
  if (found.isPending) {
    return (
      <Card title="Theme">
        <p role="status">Loading the theme.</p>
      </Card>
    )
  }
  if (found.isError) {
    return (
      <Card title="Theme">
        <p role="alert" className={styles.error}>
          {found.error.message}
        </p>
      </Card>
    )
  }
  return <ThemeCard detail={found.data} />
}

function ThemeCard({ detail }: { detail: ThemeDetail }) {
  const { theme } = detail
  const status = useSetThemeStatus(theme.id)
  const [editing, setEditing] = useState(false)
  const active = theme.status === 'active'

  return (
    <Card
      title={theme.title}
      description={labels(theme)}
      actions={
        <>
          {!editing && <Button onClick={() => setEditing(true)}>Edit details</Button>}
          <Button disabled={status.isPending} onClick={() => status.mutate(active ? 'retired' : 'active')}>
            {active ? 'Retire' : 'Reopen'}
          </Button>
        </>
      }
    >
      {status.isError && (
        <p role="alert" className={styles.error}>
          {status.error.message}
        </p>
      )}
      {editing && <EditDetails theme={theme} onDone={() => setEditing(false)} />}
      <dl className={styles.details} aria-label="Theme details">
        <Detail term="Status">
          {active ? 'Active' : 'Retired'} <ReviewBadge theme={theme} />
        </Detail>
        <Detail term="Strength set">{formatScore(String(theme.strength))}</Detail>
        <Detail term="Counts as today">{formatScore(theme.counted_strength)}</Detail>
        <Detail term="Review by">{formatIstDate(theme.review_by)}</Detail>
        <Detail term="Horizon">{HORIZON[theme.horizon]}</Detail>
        <Detail term="Stage">{STAGE[theme.stage]}</Detail>
        <Detail term="Entered">{formatIstDateTime(theme.created_at)}</Detail>
        <Detail term="Last reviewed">{formatIstDateTime(theme.reviewed_at)}</Detail>
      </dl>
      {active ? (
        <ReviewTheme theme={theme} />
      ) : (
        <p className={styles.hint}>A retired theme counts for nothing. Reopen it to review it again.</p>
      )}
      <EvidenceList detail={detail} />
      <ExposureList detail={detail} />
    </Card>
  )
}

function Detail({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function EditDetails({ theme, onDone }: { theme: Theme; onDone: () => void }) {
  const correct = useCorrectTheme(theme.id)
  const [details, setDetails] = useState<ThemeDetails>({
    title: theme.title,
    geography: theme.geography,
    driver: theme.driver,
    direction: theme.direction,
    horizon: theme.horizon,
    stage: theme.stage,
  })

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (details.title.trim() === '') return
    correct.mutate(details, { onSuccess: onDone })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Edit details">
      <DetailsFields value={details} onChange={setDetails} />
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={details.title.trim() === '' || correct.isPending}>
          {correct.isPending ? 'Saving…' : 'Save details'}
        </Button>
        <Button onClick={onDone} disabled={correct.isPending}>
          Cancel
        </Button>
      </div>
      <p className={`${styles.hint} ${styles.full}`}>
        Strength, review-by day and quotes stay as they are. The audit log keeps what each change replaced.
      </p>
      {correct.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {correct.error.message}
        </p>
      )}
    </form>
  )
}

function ReviewTheme({ theme }: { theme: Theme }) {
  const review = useReviewTheme(theme.id)
  const [strength, setStrength] = useState(theme.strength)
  const [reviewBy, setReviewBy] = useState('')
  const [saved, setSaved] = useState(false)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSaved(false)
    review.mutate(
      { strength, review_by: reviewBy || null },
      {
        onSuccess: () => {
          setReviewBy('')
          setSaved(true)
        },
      },
    )
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Review">
      <h3 className={`${styles.subheading} ${styles.full}`}>Review</h3>
      <ReviewFields
        strength={strength}
        reviewBy={reviewBy}
        onStrength={(value) => {
          setSaved(false)
          setStrength(value)
        }}
        onReviewBy={(value) => {
          setSaved(false)
          setReviewBy(value)
        }}
      />
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={review.isPending}>
          {review.isPending ? 'Saving…' : 'Save review'}
        </Button>
      </div>
      {saved && (
        <p role="status" className={`${styles.saved} ${styles.full}`}>
          Review saved. Review again by {formatIstDate(theme.review_by)}.
        </p>
      )}
      {review.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {review.error.message}
        </p>
      )}
    </form>
  )
}

function EvidenceList({ detail }: { detail: ThemeDetail }) {
  const remove = useRemoveEvidence(detail.theme.id)
  const only = detail.evidence.length === 1
  return (
    <section className={styles.evidence} aria-label="Quotes">
      <h3 className={styles.subheading}>Quotes</h3>
      <p className={styles.hint}>
        Each quote passed the quote check on its stored page when it was added. That shows the text is on the page, not
        what it means or that the theme is right.
      </p>
      {remove.isError && (
        <p role="alert" className={styles.error}>
          {remove.error.message}
        </p>
      )}
      {only && <p className={styles.hint}>A theme keeps at least one quote, so add another before removing this one.</p>}
      <ul className={styles.quotes}>
        {detail.evidence.map((evidence) => (
          <EvidenceItem
            key={evidence.id}
            evidence={evidence}
            removable={!only}
            removing={remove.isPending && remove.variables === evidence.id}
            onRemove={() => remove.mutate(evidence.id)}
          />
        ))}
      </ul>
      <AddEvidence themeId={detail.theme.id} />
    </section>
  )
}

function EvidenceItem({
  evidence,
  removable,
  removing,
  onRemove,
}: {
  evidence: Evidence
  removable: boolean
  removing: boolean
  onRemove: () => void
}) {
  const { document } = evidence
  return (
    <li className={styles.quote}>
      <div className={styles.quoteHeader}>
        <span>
          <span className={styles.title}>{document.title}</span>{' '}
          <span className={styles.hint}>
            {document.publisher}
            {document.published_on !== null && ` · ${formatIstDate(document.published_on)}`}
          </span>
        </span>
        <Link to={`/sources?document=${document.id}&page=${evidence.page_number}`}>PDF page {evidence.page_number}</Link>
      </div>
      <StoredExcerpt label="Stored text, with what comes before and after it" excerpt={evidence.excerpt} />
      <p className={styles.hint}>
        Checked with {evidence.policy} on parse #{evidence.parse_id}, added {formatIstDateTime(evidence.added_at)}.
      </p>
      <div className={styles.actions}>
        <Button
          variant="ghost"
          disabled={!removable || removing}
          onClick={onRemove}
        >
          {removing ? 'Removing…' : 'Remove quote'}
        </Button>
      </div>
    </li>
  )
}

function AddEvidence({ themeId }: { themeId: number }) {
  const add = useAddEvidence(themeId)
  const documents = useLibrary()
  const [citation, setCitation] = useState(NO_CITATION)
  const evidence = citationOf(documents, citation)
  const ready = citationReady(citation) && evidence !== null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready || evidence === null) return
    add.mutate(evidence, { onSuccess: () => setCitation(NO_CITATION) })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Add a quote">
      <h3 className={`${styles.subheading} ${styles.full}`}>Add a quote</h3>
      <CitationFields
        documents={documents}
        value={citation}
        onChange={(value) => {
          add.reset()
          setCitation(value)
        }}
      />
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!ready || add.isPending}>
          {add.isPending ? 'Checking…' : 'Add quote'}
        </Button>
      </div>
      {add.data && (
        <p role="status" className={`${styles.saved} ${styles.full}`}>
          {add.data.outcome === 'added'
            ? 'Quote added.'
            : 'That place on that page already backs this theme. Nothing was added.'}
        </p>
      )}
      {add.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {add.error.message}
        </p>
      )}
    </form>
  )
}

function ExposureList({ detail }: { detail: ThemeDetail }) {
  const themeId = detail.theme.id
  const remove = useRemoveExposure(themeId)
  const columns: readonly Column<Exposure>[] = [
    { id: 'sector', header: 'Sector', cell: (exposure) => exposure.sector_name },
    { id: 'exposure', header: 'Exposure', numeric: true, cell: (exposure) => formatScore(String(exposure.exposure)) },
    { id: 'reason', header: 'Reason', cell: (exposure) => <span className={styles.reason}>{exposure.reason}</span> },
    {
      id: 'remove',
      header: 'Remove',
      cell: (exposure) => (
        <Button
          variant="ghost"
          disabled={remove.isPending && remove.variables === exposure.sector_code}
          onClick={() => remove.mutate(exposure.sector_code)}
        >
          Remove <span className="sr-only">{exposure.sector_name}</span>
        </Button>
      ),
    },
  ]
  return (
    <section className={styles.evidence} aria-label="Sector exposure">
      <h3 className={styles.subheading}>Sector exposure</h3>
      <p className={styles.hint}>
        How this theme moves each sector, from −2 to +2. A sector not listed is not exposed. Each exposure adds its
        theme&apos;s counted strength times the exposure to that sector&apos;s macro tailwind.
      </p>
      {remove.isError && (
        <p role="alert" className={styles.error}>
          {remove.error.message}
        </p>
      )}
      <DataTable
        caption={`Sectors ${detail.theme.title} moves`}
        columns={columns}
        rows={detail.exposures}
        rowKey={(exposure) => exposure.sector_code}
        empty={<p className={styles.hint}>No sector exposure yet.</p>}
      />
      <SetExposure themeId={themeId} exposures={detail.exposures} />
    </section>
  )
}

function SetExposure({ themeId, exposures }: { themeId: number; exposures: readonly Exposure[] }) {
  const set = useSetExposure(themeId)
  const tailwind = useTailwind()
  const sectors = tailwind.data?.sectors ?? []
  const [sectorCode, setSectorCode] = useState('')
  const [exposure, setExposure] = useState(1)
  const [reason, setReason] = useState('')
  const existing = exposures.find((candidate) => candidate.sector_code === sectorCode)
  const ready = sectorCode !== '' && reason.trim() !== ''

  function choose(code: string) {
    setSectorCode(code)
    const found = exposures.find((candidate) => candidate.sector_code === code)
    if (found) {
      setExposure(found.exposure)
      setReason(found.reason)
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready) return
    set.mutate(
      { sectorCode, exposure, reason },
      {
        onSuccess: () => {
          setSectorCode('')
          setExposure(1)
          setReason('')
        },
      },
    )
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Set an exposure">
      <label className={styles.field}>
        <span>Sector</span>
        <select value={sectorCode} onChange={(event) => choose(event.target.value)}>
          <option value="">Choose a sector</option>
          {sectors.map((sector) => (
            <option key={sector.sector_code} value={sector.sector_code}>
              {sector.sector_name}
            </option>
          ))}
        </select>
      </label>
      <label className={styles.field}>
        <span>Exposure</span>
        <select value={exposure} onChange={(event) => setExposure(Number(event.target.value))}>
          {EXPOSURES.map((value) => (
            <option key={value} value={value}>
              {formatScore(String(value))}
            </option>
          ))}
        </select>
      </label>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Reason</span>
        <input type="text" maxLength={300} value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!ready || set.isPending}>
          {set.isPending ? 'Saving…' : existing ? 'Replace exposure' : 'Save exposure'}
        </Button>
      </div>
      {tailwind.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          The sector list could not be loaded.
        </p>
      )}
      {set.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {set.error.message}
        </p>
      )}
    </form>
  )
}

function TailwindCard() {
  const tailwind = useTailwind()
  const columns: readonly Column<SectorTailwind>[] = [
    { id: 'sector', header: 'Sector', cell: (sector) => sector.sector_name },
    { id: 'tailwind', header: 'Tailwind', numeric: true, cell: (sector) => formatScore(sector.tailwind) },
    {
      id: 'from',
      header: 'From',
      cell: (sector) =>
        sector.contributions.length === 0 ? (
          <span className={styles.hint}>No active theme</span>
        ) : (
          <ul className={styles.terms}>
            {sector.contributions.map((term) => (
              <li key={term.theme_id}>
                {term.title}: {formatScore(term.counted_strength)} × {formatScore(String(term.exposure))} ={' '}
                {formatScore(term.contribution)}
              </li>
            ))}
          </ul>
        ),
    },
  ]
  return (
    <Card
      title="Macro tailwind by sector"
      description={
        tailwind.data
          ? `For ${formatIstDate(tailwind.data.today)}: the sum over active themes of counted strength × exposure.`
          : 'The sum over active themes of counted strength × exposure.'
      }
    >
      {tailwind.isPending && <p role="status">Loading the tailwind.</p>}
      {tailwind.isError && (
        <p role="alert" className={styles.error}>
          {tailwind.error.message}
        </p>
      )}
      {tailwind.data && (
        <DataTable
          caption="Macro tailwind by sector"
          columns={columns}
          rows={tailwind.data.sectors}
          rowKey={(sector) => sector.sector_code}
        />
      )}
    </Card>
  )
}
