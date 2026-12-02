import { useId, useMemo, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { useStartResearch } from '../api/candidates'
import {
  useClearAuditorConcern,
  useScreenSettings,
  useSetAuditorConcern,
  useSetScreenSettings,
  useUniverseScreen,
  type AuditorConcern,
  type Held,
  type ScreenGate,
  type ScreenName,
  type ScreenSector,
  type ScreenSettings,
  type ScreenStep,
  type Step,
  type UniverseScreen as Screened,
} from '../api/screen'
import { useResearchRuns, type AllocationMode } from '../api/sectors'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Textarea } from '../components/ui/textarea'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { formatCrore, formatIstDate, formatIstDateTime, formatPercent, formatZ } from '../lib/format'
import { STATE_NAMES } from './candidateLabels'
import styles from './UniverseScreen.module.css'
import { BUCKETS } from './bucketLabels'

const HELD: Record<Held, string> = {
  top_n: 'Top N',
  early: 'Early',
  top_n_and_early: 'Top N and early',
  benchmark_tilt: 'Benchmark tilt',
}

const MODES = { concentrated: 'concentrated', benchmark_tilt: 'benchmark tilt' } as const

/** Steps from which Kushagra can set or clear an auditor concern: the name reached the gates. */
const CONCERN_STEPS: ReadonlySet<Step | null> = new Set<Step | null>([null, 'quality', 'within_sector'])

type Concerns = ReadonlyMap<string, AuditorConcern>

function BucketCell({ name }: { name: ScreenName }) {
  return (
    <span className={styles.stack}>
      {BUCKETS[name.bucket]}
      {name.amfi_rank !== null && <span className={styles.codes}>Rank {name.amfi_rank}</span>}
    </span>
  )
}

function CompanyCell({ name }: { name: ScreenName }) {
  return (
    <span className={styles.stack}>
      <Link to={`/dossier/${name.isin}`}>{name.name}</Link>
      <span className={styles.codes}>{name.symbol ?? name.isin}</span>
    </span>
  )
}

function SectorRankCell({ name }: { name: ScreenName }) {
  if (name.sector_rank === null) return <>–</>
  return (
    <>
      {name.sector_rank} of {name.sector_ranked}
    </>
  )
}

function CompositeCell({ name }: { name: ScreenName }) {
  return (
    <span className={styles.stack}>
      {formatZ(name.composite, 4)}
      {name.partial && <span className={styles.codes}>Partial</span>}
    </span>
  )
}

/** The gates that passed a name without judging it, because the data was missing. */
function NotesCell({ name }: { name: ScreenName }) {
  const notes = name.gates.filter((check) => check.outcome === 'not_judged')
  if (notes.length === 0) return <>–</>
  return (
    <span className={styles.stack}>
      {notes.map((check) => (
        <span key={check.gate} className={styles.reason}>
          {check.detail}
        </span>
      ))}
    </span>
  )
}

export function UniverseScreen() {
  const runs = useResearchRuns()
  const [chosen, setChosen] = useState<number | null>(null)
  const runId = useId()
  const list = runs.data ?? []
  const selected = chosen ?? list[0]?.id ?? null
  const screened = useUniverseScreen(selected)

  return (
    <Page>
      <PageHeader
        title="Screen"
        description="Narrows the Nifty 500 to a shortlist worth researching, for one research run: members on the run’s date, in the sectors its weights hold, in an AMFI market-cap bucket that may pass, with enough daily trading, through the quality gates, then the top K per sector by company score. It is worked out when you open it, under the sector weight settings, screen settings and auditor concerns in force now."
      />
      <Card title="Research run">
        {runs.isPending && <LoadingSkeleton shapes={['table']}>Loading the research runs.</LoadingSkeleton>}
        {runs.isError && (
          <p role="alert" className={styles.error}>
            {runs.error.message}
          </p>
        )}
        {runs.data && list.length === 0 && (
          <p className={styles.hint}>No run yet. Take one on the Sectors screen; the screen starts from its weights.</p>
        )}
        {selected !== null && (
          <div className={styles.field}>
            <label htmlFor={runId}>Run</label>
            <NativeSelect id={runId} value={selected} onChange={(event) => setChosen(Number(event.target.value))}>
              {list.map((run) => (
                <option key={run.id} value={run.id}>
                  {formatIstDateTime(run.taken_at)}
                  {run.by_schedule ? ', monthly job' : ''}
                </option>
              ))}
            </NativeSelect>
          </div>
        )}
        {screened.data && <RunNote screened={screened.data} />}
        {screened.isPending && selected !== null && <LoadingSkeleton shapes={['table']}>Screening the run.</LoadingSkeleton>}
        {screened.isError && (
          <p role="alert" className={styles.error}>
            {screened.error.message}
          </p>
        )}
      </Card>
      {screened.data && <Results screened={screened.data} />}
      <SettingsCard />
    </Page>
  )
}

function RunNote({ screened }: { screened: Screened }) {
  const { allocation, settings, cap_list: capList } = screened
  return (
    <p className={styles.hint}>
      Members on {formatIstDate(screened.day)}. Sectors from {MODES[allocation.mode]} weights; small caps pass only in the
      top {allocation.top_n} sectors by composite or early ones.{' '}
      {capList
        ? `Market caps from AMFI’s list for the six months ended ${formatIstDate(capList.period_end)}.`
        : 'No AMFI market-cap list had been loaded by the run’s moment.'}{' '}
      Liquidity floors {formatCrore(settings.large_mid_floor)} for large and mid caps and {formatCrore(settings.small_floor)}{' '}
      for small caps, on the median of the last 20 sessions’ close × volume. The top {settings.top_k} per sector by
      company score make the shortlist.
    </p>
  )
}

function Results({ screened }: { screened: Screened }) {
  const concerns = useMemo(
    () => new Map(screened.auditor_concerns.map((concern) => [concern.isin, concern])),
    [screened.auditor_concerns],
  )
  return (
    <>
      <Card title="Funnel" description="How many names each step took in, dropped and passed on.">
        <Funnel steps={screened.steps} />
      </Card>
      <SectorsCard sectors={screened.sectors} mode={screened.allocation.mode} />
      <GatesCard gates={screened.gates} concerns={screened.auditor_concerns} />
      <ShortlistCard
        names={screened.names}
        concerns={concerns}
        topK={screened.settings.top_k}
        runId={screened.run_id}
      />
      <DroppedCard names={screened.names} steps={screened.steps} concerns={concerns} />
    </>
  )
}

function Funnel({ steps }: { steps: readonly ScreenStep[] }) {
  const total = steps[0]?.entered ?? 0
  return (
    <ol className={styles.funnel} aria-label="Funnel">
      {steps.map((step, index) => {
        const width = total === 0 ? 0 : Math.round((step.passed / total) * 1000) / 10
        return (
          <li key={step.step} className={styles.step}>
            <div className={styles.stepHead}>
              <span className={styles.stepName}>
                {index + 1}. {step.name}
              </span>
              <span className={`${styles.stepCounts} tabular`}>
                {step.entered} in · {step.dropped} out · {step.passed} passed
              </span>
            </div>
            <div className={styles.bar} aria-hidden="true">
              <div className={styles.fill} style={{ width: `${width}%` }} />
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function sentence(clause: string): string {
  return `${clause.charAt(0).toUpperCase()}${clause.slice(1)}.`
}

// The mark sits under the sector's name so it shows at 320 px without scrolling the table.
function SectorName({ sector, mode }: { sector: ScreenSector; mode: AllocationMode }) {
  if (!sector.no_candidate) return sector.sector_name
  return (
    <span className={styles.marked}>
      {sector.sector_name}
      <StatusBadge status="warning" label={mode === 'concentrated' ? 'No weight' : 'Nothing to shortlist'} />
    </span>
  )
}

function HeldAs({ sector, mode }: { sector: ScreenSector; mode: AllocationMode }) {
  if (!sector.held_as) return <span className={styles.reason}>{sector.detail}</span>
  if (!sector.no_candidate) return HELD[sector.held_as]
  return (
    <span className={styles.stack}>
      <span>{HELD[sector.held_as]}</span>
      <span className={styles.reason}>
        {mode === 'concentrated' ? '' : 'Keeps its weight, as benchmark tilt follows the index. '}
        {sentence(sector.no_candidate.detail)}
      </span>
    </span>
  )
}

function SectorsCard({ sectors, mode }: { sectors: readonly ScreenSector[]; mode: AllocationMode }) {
  const columns: readonly Column<ScreenSector>[] = [
    { id: 'sector', header: 'Sector', cell: (sector) => <SectorName sector={sector} mode={mode} /> },
    { id: 'composite', header: 'Composite', numeric: true, cell: (sector) => formatZ(sector.composite) },
    { id: 'rank', header: 'Rank', numeric: true, cell: (sector) => sector.rank ?? '–' },
    { id: 'weight', header: 'Weight', numeric: true, cell: (sector) => formatPercent(sector.weight) },
    {
      id: 'held',
      header: 'Held as',
      cell: (sector) => <HeldAs sector={sector} mode={mode} />,
    },
    {
      id: 'small',
      header: 'Small caps',
      cell: (sector) => (sector.held_as === null ? '–' : sector.small_caps ? 'Can pass' : 'Drop at step 3'),
    },
  ]
  return (
    <Card
      title="Sectors"
      description="Step 2 keeps the sectors the run’s weights select. In concentrated mode a selected sector where no name reaches the shortlist gets no weight, and the other selected sectors share it. Small caps pass step 3 only in the top N sectors by composite or an early one."
    >
      <DataTable caption="Sectors" columns={columns} rows={sectors} rowKey={(sector) => sector.sector_code} />
    </Card>
  )
}

function GatesCard({ gates, concerns }: { gates: readonly ScreenGate[]; concerns: readonly AuditorConcern[] }) {
  const clear = useClearAuditorConcern()
  return (
    <Card
      title="Quality gates"
      description="Step 5. Each gate is a hard filter with its reason; a gate without the data to judge lets the name pass with a note."
    >
      <ul className={styles.gates} aria-label="Quality gates">
        {gates.map((gate) => (
          <li key={gate.gate} className={styles.gate}>
            <span className={styles.stepName}>
              {gate.name}
              <span className={styles.state}>{gate.applied ? 'On' : 'Not applied'}</span>
            </span>
            <span className={styles.reason}>{gate.detail}</span>
          </li>
        ))}
      </ul>
      {concerns.length > 0 && (
        <>
          <h3 className={styles.subhead}>Auditor concerns set</h3>
          <ul className={styles.gates} aria-label="Auditor concerns">
            {concerns.map((concern) => (
              <li key={concern.isin} className={styles.concern}>
                <span className={styles.stack}>
                  {concern.name}
                  <span className={styles.codes}>
                    {concern.symbol ?? concern.isin}, set {formatIstDate(concern.set_at.slice(0, 10))}
                  </span>
                  <span className={styles.reason}>{concern.reason}</span>
                </span>
                <Button
                  variant="ghost"
                  disabled={clear.isPending}
                  aria-label={`Clear the auditor concern on ${concern.name}`}
                  onClick={() => clear.mutate(concern.isin)}
                >
                  Clear
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
      {clear.isError && (
        <p role="alert" className={styles.error}>
          {clear.error.message}
        </p>
      )}
    </Card>
  )
}

function SectorFilter({
  names,
  value,
  onChange,
}: {
  names: readonly ScreenName[]
  value: string
  onChange: (value: string) => void
}) {
  const id = useId()
  const sectors = useMemo(() => {
    const seen = new Map<string, string>()
    for (const name of names) seen.set(name.sector_code, name.sector_name)
    return [...seen]
  }, [names])
  return (
    <div className={styles.field}>
      <label htmlFor={id}>Sector</label>
      <NativeSelect id={id} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="all">All sectors</option>
        {sectors.map(([code, label]) => (
          <option key={code} value={code}>
            {label}
          </option>
        ))}
      </NativeSelect>
    </div>
  )
}

/** Opens the concern form for a name, or clears the concern it has. */
function ConcernAction({
  name,
  concerns,
  onEdit,
}: {
  name: ScreenName
  concerns: Concerns
  onEdit: (name: ScreenName) => void
}) {
  const clear = useClearAuditorConcern()
  if (!CONCERN_STEPS.has(name.dropped_at)) return <>–</>
  if (concerns.has(name.isin)) {
    return (
      <Button
        variant="ghost"
        disabled={clear.isPending}
        aria-label={`Clear the auditor concern on ${name.name}`}
        onClick={() => clear.mutate(name.isin)}
      >
        Clear concern
      </Button>
    )
  }
  return (
    <Button variant="ghost" aria-label={`Set an auditor concern on ${name.name}`} onClick={() => onEdit(name)}>
      Set concern
    </Button>
  )
}

function ConcernForm({ name, onDone }: { name: ScreenName; onDone: () => void }) {
  const save = useSetAuditorConcern()
  const [reason, setReason] = useState('')
  const id = useId()

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate({ isin: name.isin, reason }, { onSuccess: onDone })
  }

  return (
    <form className={styles.concernForm} onSubmit={submit} aria-label={`Auditor concern on ${name.name}`}>
      <label className={styles.field} htmlFor={id}>
        <span>
          Auditor concern on {name.name} ({name.symbol ?? name.isin})
        </span>
      </label>
      <Textarea
        id={id}
        rows={2}
        maxLength={500}
        value={reason}
        className={styles.textarea}
        placeholder="What the auditor said, and where"
        onChange={(event) => setReason(event.target.value)}
        autoFocus
      />
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={save.isPending || reason.trim() === ''}>
          {save.isPending ? 'Saving…' : 'Set concern'}
        </Button>
        <Button onClick={onDone}>Cancel</Button>
      </div>
      <p className={styles.hint}>While it is set, the quality gates drop the name in every run’s screen.</p>
      {save.isError && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}

/** Starts research on a shortlisted name from this run, or links to it on the candidate board. */
function ResearchCell({ name, runId }: { name: ScreenName; runId: number }) {
  const start = useStartResearch()
  if (name.candidate_state !== null) {
    return <Link to={`/candidates?isin=${name.isin}`}>{STATE_NAMES[name.candidate_state]}</Link>
  }
  return (
    <span className={styles.stack}>
      <Button
        variant="ghost"
        disabled={start.isPending}
        aria-label={`Start research on ${name.name}`}
        onClick={() => start.mutate({ isin: name.isin, runId })}
      >
        Start research
      </Button>
      {start.isError && (
        <span role="alert" className={styles.error}>
          {start.error.message}
        </span>
      )}
    </span>
  )
}

function ShortlistCard({
  names,
  concerns,
  topK,
  runId,
}: {
  names: readonly ScreenName[]
  concerns: Concerns
  topK: string
  runId: number
}) {
  const [sector, setSector] = useState('all')
  const [editing, setEditing] = useState<ScreenName | null>(null)
  const shortlisted = useMemo(() => names.filter((name) => name.dropped_at === null), [names])
  const rows = shortlisted.filter((name) => sector === 'all' || name.sector_code === sector)
  const columns: readonly Column<ScreenName>[] = [
    { id: 'company', header: 'Company', cell: (name) => <CompanyCell name={name} /> },
    { id: 'sector', header: 'Sector', cell: (name) => name.sector_name },
    { id: 'rank', header: 'Sector rank', numeric: true, cell: (name) => <SectorRankCell name={name} /> },
    { id: 'composite', header: 'Company score', numeric: true, cell: (name) => <CompositeCell name={name} /> },
    { id: 'bucket', header: 'Market cap (AMFI)', cell: (name) => <BucketCell name={name} /> },
    { id: 'traded', header: 'Median traded value', numeric: true, cell: (name) => formatCrore(name.traded_value) },
    {
      id: 'concern',
      header: 'Auditor',
      cell: (name) => <ConcernAction name={name} concerns={concerns} onEdit={setEditing} />,
    },
    { id: 'notes', header: 'Gate notes', cell: (name) => <NotesCell name={name} /> },
    { id: 'research', header: 'Research', cell: (name) => <ResearchCell name={name} runId={runId} /> },
  ]
  return (
    <Card
      title="Shortlist"
      description={`The top ${topK} per sector by company score among the names that passed the gates. The sector rank is against every member of the sector, so it can be below ${topK} when a name above it failed a gate.`}
    >
      <div className={styles.filters}>
        <SectorFilter names={shortlisted} value={sector} onChange={setSector} />
        <span className={styles.shown}>
          {rows.length} of {shortlisted.length}
        </span>
      </div>
      {editing && <ConcernForm key={editing.isin} name={editing} onDone={() => setEditing(null)} />}
      <DataTable
        caption="Shortlist"
        columns={columns}
        rows={rows}
        rowKey={(name) => String(name.instrument_id)}
        empty={<p className={styles.hint}>No name made the shortlist.</p>}
      />
    </Card>
  )
}

function DroppedCard({
  names,
  steps,
  concerns,
}: {
  names: readonly ScreenName[]
  steps: readonly ScreenStep[]
  concerns: Concerns
}) {
  const [step, setStep] = useState<Step | 'all'>('all')
  const [sector, setSector] = useState('all')
  const [editing, setEditing] = useState<ScreenName | null>(null)
  const stepId = useId()
  const dropped = useMemo(() => names.filter((name) => name.dropped_at !== null), [names])
  const numbers = new Map(steps.map((item, index) => [item.step, index + 1]))
  const stepNames = new Map(steps.map((item) => [item.step, item.name]))
  const rows = dropped.filter(
    (name) => (step === 'all' || name.dropped_at === step) && (sector === 'all' || name.sector_code === sector),
  )
  const columns: readonly Column<ScreenName>[] = [
    { id: 'company', header: 'Company', cell: (name) => <CompanyCell name={name} /> },
    {
      id: 'step',
      header: 'Dropped at',
      cell: (name) => (name.dropped_at ? `${numbers.get(name.dropped_at)}. ${stepNames.get(name.dropped_at)}` : '–'),
    },
    { id: 'sector', header: 'Sector', cell: (name) => name.sector_name },
    { id: 'bucket', header: 'Market cap (AMFI)', cell: (name) => <BucketCell name={name} /> },
    { id: 'traded', header: 'Median traded value', numeric: true, cell: (name) => formatCrore(name.traded_value) },
    { id: 'reason', header: 'Why', cell: (name) => <span className={styles.reason}>{name.reason}</span> },
    {
      id: 'concern',
      header: 'Auditor',
      cell: (name) => <ConcernAction name={name} concerns={concerns} onEdit={setEditing} />,
    },
  ]
  return (
    <Card title="Dropped" description="Each name stops at the first step it fails, with the reason.">
      <div className={styles.filters}>
        <div className={styles.field}>
          <label htmlFor={stepId}>Step</label>
          <NativeSelect
            id={stepId}
            value={step}
            onChange={(event) => setStep(steps.find((item) => item.step === event.target.value)?.step ?? 'all')}
          >
            <option value="all">All steps</option>
            {steps
              .filter((item) => item.step !== 'nifty_500')
              .map((item) => (
                <option key={item.step} value={item.step}>
                  {numbers.get(item.step)}. {item.name}
                </option>
              ))}
          </NativeSelect>
        </div>
        <SectorFilter names={dropped} value={sector} onChange={setSector} />
        <span className={styles.shown}>
          {rows.length} of {dropped.length}
        </span>
      </div>
      {editing && <ConcernForm key={editing.isin} name={editing} onDone={() => setEditing(null)} />}
      <DataTable
        caption="Dropped"
        columns={columns}
        rows={rows}
        rowKey={(name) => String(name.instrument_id)}
        empty={<p className={styles.hint}>No name dropped here.</p>}
      />
    </Card>
  )
}

interface Draft {
  large_mid_floor?: string
  small_floor?: string
  negative_ocf_gate?: boolean
  negative_ocf_years?: string
  leverage_gate?: boolean
  top_k?: string
  limits?: Readonly<Record<string, string>>
}

function SettingsCard() {
  const settings = useScreenSettings()
  if (settings.isPending) return <LoadingSkeleton shapes={['form']}>Loading the screen settings.</LoadingSkeleton>
  if (settings.isError) {
    return (
      <p role="alert" className={styles.error}>
        {settings.error.message}
      </p>
    )
  }
  return <SettingsForm saved={settings.data} />
}

function SettingsForm({ saved }: { saved: ScreenSettings }) {
  const save = useSetScreenSettings()
  const [draft, setDraft] = useState<Draft>({})
  const value = {
    large_mid_floor: draft.large_mid_floor ?? saved.large_mid_floor,
    small_floor: draft.small_floor ?? saved.small_floor,
    negative_ocf_gate: draft.negative_ocf_gate ?? saved.negative_ocf_gate,
    negative_ocf_years: draft.negative_ocf_years ?? saved.negative_ocf_years,
    leverage_gate: draft.leverage_gate ?? saved.leverage_gate,
    top_k: draft.top_k ?? saved.top_k,
  }
  const limit = (code: string, fallback: string) => draft.limits?.[code] ?? fallback

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate(
      {
        ...value,
        leverage_limits: saved.leverage_limits.map((item) => ({
          sector_code: item.sector_code,
          limit: limit(item.sector_code, item.limit),
        })),
      },
      { onSuccess: () => setDraft({}) },
    )
  }

  return (
    <Card
      title="Screen settings"
      description="Liquidity floors for step 4, the quality gates of step 5 and K for step 6. Every run’s screen uses the settings in force when you open it."
    >
      <form className={styles.settings} onSubmit={submit} aria-label="Screen settings">
        <fieldset className={styles.group}>
          <legend>Liquidity floors, ₹ crore</legend>
          <label className={styles.field}>
            <span>Large and mid caps</span>
            <Input
              inputMode="numeric"
              className={styles.number}
              value={value.large_mid_floor}
              onChange={(event) => setDraft({ ...draft, large_mid_floor: event.target.value })}
            />
          </label>
          <label className={styles.field}>
            <span>Small caps</span>
            <Input
              inputMode="numeric"
              className={styles.number}
              value={value.small_floor}
              onChange={(event) => setDraft({ ...draft, small_floor: event.target.value })}
            />
          </label>
          <p className={styles.hint}>Each a whole number of crore from 1 to 1000.</p>
        </fieldset>
        <fieldset className={styles.group}>
          <legend>Negative operating cash flow</legend>
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={value.negative_ocf_gate}
              onChange={(event) => setDraft({ ...draft, negative_ocf_gate: event.target.checked })}
            />
            Drop names with negative cash flow
          </label>
          <label className={styles.field}>
            <span>Negative years of the last 5</span>
            <Input
              inputMode="numeric"
              className={styles.number}
              value={value.negative_ocf_years}
              onChange={(event) => setDraft({ ...draft, negative_ocf_years: event.target.value })}
            />
          </label>
          <p className={styles.hint}>1 to 5. Not for financials.</p>
        </fieldset>
        <fieldset className={styles.group}>
          <legend>Total liabilities to equity</legend>
          <label className={styles.check}>
            <input
              type="checkbox"
              checked={value.leverage_gate}
              onChange={(event) => setDraft({ ...draft, leverage_gate: event.target.checked })}
            />
            Drop names above their sector’s limit
          </label>
          <p className={styles.hint}>
            A stand-in for debt to equity: Upstox sends no borrowings, so every liability counts. Each limit from 0.1 to
            100, at most 2 decimal places. Not for financials.
          </p>
          <div className={styles.limits}>
            {saved.leverage_limits.map((item) => (
              <label key={item.sector_code} className={styles.field}>
                <span>{item.sector_name}</span>
                <Input
                  inputMode="decimal"
                  className={styles.number}
                  value={limit(item.sector_code, item.limit)}
                  onChange={(event) =>
                    setDraft({ ...draft, limits: { ...draft.limits, [item.sector_code]: event.target.value } })
                  }
                />
              </label>
            ))}
          </div>
        </fieldset>
        <fieldset className={styles.group}>
          <legend>Shortlist</legend>
          <label className={styles.field}>
            <span>K, names kept per sector</span>
            <Input
              inputMode="numeric"
              className={styles.number}
              value={value.top_k}
              onChange={(event) => setDraft({ ...draft, top_k: event.target.value })}
            />
          </label>
          <p className={styles.hint}>1 to 20.</p>
        </fieldset>
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={save.isPending}>
            {save.isPending ? 'Saving…' : 'Save settings'}
          </Button>
        </div>
      </form>
      <p role="status" className={styles.saved}>
        {save.isSuccess && 'Settings saved. The screen above uses them.'}
      </p>
      {save.isError && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </Card>
  )
}
