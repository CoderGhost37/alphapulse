import { useId, useMemo, useState, type FormEvent } from 'react'
import {
  useScreenSettings,
  useSetScreenSettings,
  useUniverseScreen,
  type Bucket,
  type Held,
  type ScreenName,
  type ScreenSector,
  type ScreenStep,
  type Step,
  type UniverseScreen as Screened,
} from '../api/screen'
import { useResearchRuns } from '../api/sectors'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatCrore, formatIstDate, formatIstDateTime, formatPercent, formatZ } from '../lib/format'
import styles from './UniverseScreen.module.css'

const BUCKETS: Record<Bucket, string> = {
  large: 'Large cap',
  mid: 'Mid cap',
  small: 'Small cap',
  not_in_list: 'Not in AMFI list',
  not_loaded: 'No AMFI list',
}

const HELD: Record<Held, string> = {
  top_n: 'Top N',
  early: 'Early',
  top_n_and_early: 'Top N and early',
  benchmark_tilt: 'Benchmark tilt',
}

const MODES = { concentrated: 'concentrated', benchmark_tilt: 'benchmark tilt' } as const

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
      {name.name}
      <span className={styles.codes}>{name.symbol ?? name.isin}</span>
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
        description="Narrows the Nifty 500 to the names worth researching, for one research run: members on the run’s date, in the sectors its weights hold, in an AMFI market-cap bucket that may pass, with enough daily trading. It is worked out when you open it, under the sector weight settings and liquidity floors in force now. Quality gates and the within-sector score come later."
      />
      <Card title="Research run">
        {runs.isPending && <p className={styles.hint}>Loading the research runs.</p>}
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
            <select id={runId} value={selected} onChange={(event) => setChosen(Number(event.target.value))}>
              {list.map((run) => (
                <option key={run.id} value={run.id}>
                  {formatIstDateTime(run.taken_at)}
                  {run.by_schedule ? ', monthly job' : ''}
                </option>
              ))}
            </select>
          </div>
        )}
        {screened.data && <RunNote screened={screened.data} />}
        {screened.isPending && selected !== null && <p className={styles.hint}>Screening the run.</p>}
        {screened.isError && (
          <p role="alert" className={styles.error}>
            {screened.error.message}
          </p>
        )}
      </Card>
      {screened.data && <Results screened={screened.data} />}
      <FloorsCard />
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
      for small caps, on the median of the last 20 sessions’ close × volume.
    </p>
  )
}

function Results({ screened }: { screened: Screened }) {
  return (
    <>
      <Card title="Funnel" description="How many names each step took in, dropped and passed on.">
        <Funnel steps={screened.steps} />
      </Card>
      <SectorsCard sectors={screened.sectors} />
      <PassedCard names={screened.names} />
      <DroppedCard names={screened.names} steps={screened.steps} />
    </>
  )
}

function Funnel({ steps }: { steps: readonly ScreenStep[] }) {
  const total = steps[0]?.entered ?? 0
  return (
    <ol className={styles.funnel} aria-label="Funnel">
      {steps.map((step, index) => {
        const kept = step.passed ?? step.entered
        const width = total === 0 ? 0 : Math.round((kept / total) * 1000) / 10
        return (
          <li key={step.step} className={styles.step}>
            <div className={styles.stepHead}>
              <span className={styles.stepName}>
                {index + 1}. {step.name}
              </span>
              <span className={`${styles.stepCounts} tabular`}>
                {step.built ? `${step.entered} in · ${step.dropped ?? 0} out · ${step.passed ?? 0} passed` : 'Not built yet'}
              </span>
            </div>
            <div className={styles.bar} aria-hidden="true">
              <div className={step.built ? styles.fill : styles.fillMuted} style={{ width: `${width}%` }} />
            </div>
            {step.needs && <p className={styles.hint}>Needs: {step.needs}</p>}
          </li>
        )
      })}
    </ol>
  )
}

function SectorsCard({ sectors }: { sectors: readonly ScreenSector[] }) {
  const columns: readonly Column<ScreenSector>[] = [
    { id: 'sector', header: 'Sector', cell: (sector) => sector.sector_name },
    { id: 'composite', header: 'Composite', numeric: true, cell: (sector) => formatZ(sector.composite) },
    { id: 'rank', header: 'Rank', numeric: true, cell: (sector) => sector.rank ?? '–' },
    { id: 'weight', header: 'Weight', numeric: true, cell: (sector) => formatPercent(sector.weight) },
    {
      id: 'held',
      header: 'Held as',
      cell: (sector) => (sector.held_as ? HELD[sector.held_as] : <span className={styles.reason}>{sector.detail}</span>),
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
      description="Step 2 keeps the sectors the run’s weights hold. Small caps pass step 3 only in the top N sectors by composite or an early one."
    >
      <DataTable caption="Sectors" columns={columns} rows={sectors} rowKey={(sector) => sector.sector_code} />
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
      <select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="all">All sectors</option>
        {sectors.map(([code, label]) => (
          <option key={code} value={code}>
            {label}
          </option>
        ))}
      </select>
    </div>
  )
}

function PassedCard({ names }: { names: readonly ScreenName[] }) {
  const [sector, setSector] = useState('all')
  const passed = useMemo(() => names.filter((name) => name.dropped_at === null), [names])
  const rows = passed.filter((name) => sector === 'all' || name.sector_code === sector)
  const columns: readonly Column<ScreenName>[] = [
    { id: 'company', header: 'Company', cell: (name) => <CompanyCell name={name} /> },
    { id: 'sector', header: 'Sector', cell: (name) => name.sector_name },
    { id: 'bucket', header: 'Market cap (AMFI)', cell: (name) => <BucketCell name={name} /> },
    { id: 'traded', header: 'Median traded value', numeric: true, cell: (name) => formatCrore(name.traded_value) },
  ]
  return (
    <Card title="Passed" description="Names through every built step, waiting for the quality gates and the within-sector score.">
      <div className={styles.filters}>
        <SectorFilter names={passed} value={sector} onChange={setSector} />
        <span className={styles.shown}>
          {rows.length} of {passed.length}
        </span>
      </div>
      <DataTable
        caption="Passed"
        columns={columns}
        rows={rows}
        rowKey={(name) => String(name.instrument_id)}
        empty={<p className={styles.hint}>No name passed.</p>}
      />
    </Card>
  )
}

function DroppedCard({ names, steps }: { names: readonly ScreenName[]; steps: readonly ScreenStep[] }) {
  const [step, setStep] = useState<Step | 'all'>('all')
  const [sector, setSector] = useState('all')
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
  ]
  return (
    <Card title="Dropped" description="Each name stops at the first step it fails, with the reason.">
      <div className={styles.filters}>
        <div className={styles.field}>
          <label htmlFor={stepId}>Step</label>
          <select
            id={stepId}
            value={step}
            onChange={(event) => setStep(steps.find((item) => item.step === event.target.value)?.step ?? 'all')}
          >
            <option value="all">All steps</option>
            {steps
              .filter((item) => item.built && item.step !== 'nifty_500')
              .map((item) => (
                <option key={item.step} value={item.step}>
                  {numbers.get(item.step)}. {item.name}
                </option>
              ))}
          </select>
        </div>
        <SectorFilter names={dropped} value={sector} onChange={setSector} />
        <span className={styles.shown}>
          {rows.length} of {dropped.length}
        </span>
      </div>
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

function FloorsCard() {
  const settings = useScreenSettings()
  const save = useSetScreenSettings()
  const [draft, setDraft] = useState<{ large_mid_floor?: string; small_floor?: string }>({})

  if (settings.isPending) return null
  if (settings.isError) {
    return (
      <p role="alert" className={styles.error}>
        {settings.error.message}
      </p>
    )
  }
  const saved = settings.data
  const largeMid = draft.large_mid_floor ?? saved.large_mid_floor
  const small = draft.small_floor ?? saved.small_floor

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate(
      { large_mid_floor: largeMid, small_floor: small },
      { onSuccess: () => setDraft({}) },
    )
  }

  return (
    <Card
      title="Liquidity floors"
      description="The least median daily traded value a name needs at step 4, in whole crore. Every run’s screen uses the floors in force when you open it."
    >
      <form className={styles.filters} onSubmit={submit} aria-label="Liquidity floors">
        <label className={styles.field}>
          <span>Large and mid caps, ₹ crore</span>
          <input
            inputMode="numeric"
            className={styles.number}
            value={largeMid}
            onChange={(event) => setDraft({ ...draft, large_mid_floor: event.target.value })}
          />
        </label>
        <label className={styles.field}>
          <span>Small caps, ₹ crore</span>
          <input
            inputMode="numeric"
            className={styles.number}
            value={small}
            onChange={(event) => setDraft({ ...draft, small_floor: event.target.value })}
          />
        </label>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save floors'}
        </Button>
      </form>
      <p className={styles.hint}>Each a whole number of crore from 1 to 1000.</p>
      <p role="status" className={styles.saved}>
        {save.isSuccess && 'Floors saved. The screen above uses them.'}
      </p>
      {save.isError && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </Card>
  )
}
