import { useId, useState, type FormEvent } from 'react'
import {
  useAllocationSettings,
  useSetAllocationSettings,
  type Allocation,
  type AllocationMode,
  type AllocationRow,
  type AllocationSettings,
  type ResearchRun,
} from '../api/sectors'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge } from '../components/StatusBadge'
import { formatExact, formatIstDateTime, formatPercent, formatRatio, formatZ } from '../lib/format'
import styles from './ScoresCard.module.css'

const MODES: Record<AllocationMode, string> = {
  concentrated: 'Concentrated',
  benchmark_tilt: 'Benchmark tilt',
}
const MODE_KEYS = ['concentrated', 'benchmark_tilt'] as const satisfies readonly AllocationMode[]

function settingsText(settings: AllocationSettings): string {
  const lambda = `λ ${formatExact(settings.lambda)}`
  if (settings.mode === 'concentrated') {
    return `Concentrated: the top ${settings.top_n} sectors by composite and every early sector with a composite above 0, ${lambda}, each capped at ${settings.sector_cap}%.`
  }
  return `Benchmark tilt: every sector, ${lambda}, each between ${formatExact(settings.tilt_low)}× and ${formatExact(settings.tilt_high)}× its Nifty 500 weight.`
}

function formulaText(settings: AllocationSettings): string {
  if (settings.mode === 'concentrated') {
    return 'w = 100% × exp(λ·z) ÷ the sum of exp(λ·z) over the selected sectors, z being the composite. A selected sector where the screen can shortlist no name gets no weight, and the others share it. A sector above the cap is held at it and the excess spread over the others in proportion to exp(λ·z), until none is above. What the cap leaves is unallocated.'
  }
  return 'w = 100% × b·exp(λ·z) ÷ the sum of b·exp(λ·z) over every sector, b being the sector’s share of the Nifty 500’s market cap on the run’s date and z its composite. A sector outside its bounds is held at the bound and the rest spread over the others in proportion to b·exp(λ·z). A sector where the screen can shortlist no name keeps its weight.'
}

function reason(row: AllocationRow, settings: AllocationSettings): string {
  const parts: string[] = []
  switch (row.selected_as) {
    case 'top_n':
      parts.push(`Top ${settings.top_n}`)
      break
    case 'early':
      parts.push('Early, composite above 0')
      break
    case 'top_n_and_early':
      parts.push(`Top ${settings.top_n} and early`)
      break
    case null:
      break
    default: {
      const unknown: never = row.selected_as
      return unknown
    }
  }
  if (row.bound === 'high') {
    parts.push(
      settings.mode === 'concentrated'
        ? `Held at the ${settings.sector_cap}% cap`
        : `Held at ${formatExact(settings.tilt_high)}× the benchmark`,
    )
  }
  if (row.bound === 'low') parts.push(`Held at ${formatExact(settings.tilt_low)}× the benchmark`)
  // The badge says "No weight", so the row gives only why.
  if (row.no_candidate && settings.mode === 'concentrated') parts.push(sentence(row.no_candidate.detail))
  else if (row.detail) parts.push(row.detail)
  return parts.join('. ') || '–'
}

function sentence(clause: string): string {
  return `${clause.charAt(0).toUpperCase()}${clause.slice(1)}.`
}

// The mark sits under the sector's name so it shows at 320 px without scrolling the table.
function SectorName({ row, settings }: { row: AllocationRow; settings: AllocationSettings }) {
  if (!row.no_candidate) return row.sector_name
  return (
    <span className={styles.marked}>
      {row.sector_name}
      <StatusBadge status="warning" label={settings.mode === 'concentrated' ? 'No weight' : 'Nothing to shortlist'} />
    </span>
  )
}

function WeightsTable({ allocation }: { allocation: Allocation }) {
  const settings = allocation.settings
  const tilt = settings.mode === 'benchmark_tilt'
  const columns: readonly Column<AllocationRow>[] = [
    { id: 'sector', header: 'Sector', cell: (row) => <SectorName row={row} settings={settings} /> },
    { id: 'composite', header: 'Composite (z)', numeric: true, cell: (row) => formatZ(row.composite, 4) },
    { id: 'exp', header: 'exp(λ·z)', numeric: true, cell: (row) => formatRatio(row.exp_term) },
    ...(tilt
      ? [
          {
            id: 'benchmark',
            header: 'Nifty 500 weight',
            numeric: true,
            cell: (row: AllocationRow) => formatPercent(row.benchmark_weight),
          },
        ]
      : []),
    { id: 'weight', header: 'Weight', numeric: true, cell: (row) => formatPercent(row.weight) },
    { id: 'reason', header: 'Why', cell: (row) => reason(row, settings) },
  ]
  return (
    <>
      <p className={styles.note}>{settingsText(settings)}</p>
      <p className={styles.hint}>{formulaText(settings)}</p>
      {allocation.detail && <p className={styles.note}>{allocation.detail}</p>}
      {allocation.rows.length > 0 && (
        <DataTable caption="Sector weights" columns={columns} rows={allocation.rows} rowKey={(row) => row.sector_code} />
      )}
      {allocation.rows.length > 0 && allocation.unallocated !== '0.00' && (
        <p className={styles.note}>Unallocated, held as cash: {formatPercent(allocation.unallocated)}</p>
      )}
    </>
  )
}

export function SectorWeightsCard({ run }: { run: ResearchRun | undefined }) {
  return (
    <Card
      title="Sector weights"
      description="Target sector weights from the selected run’s composites, under the settings below. Changing the settings changes the weights shown, never the run. These are suggestions; you place every order yourself."
    >
      {run && (
        <p className={styles.hint}>Run of {formatIstDateTime(run.run.taken_at)}.</p>
      )}
      {run ? <WeightsTable allocation={run.allocation} /> : <p className={styles.hint}>No run yet. Take one in Sector scores to see its weights.</p>}
      <SettingsForm />
    </Card>
  )
}

interface Draft {
  mode?: AllocationMode
  top_n?: string
  lambda?: string
  sector_cap?: string
}

function SettingsForm() {
  const settings = useAllocationSettings()
  const save = useSetAllocationSettings()
  const [draft, setDraft] = useState<Draft>({})
  const modeId = useId()

  if (settings.isPending) return <LoadingSkeleton shapes={['form']}>Loading the sector weight settings.</LoadingSkeleton>
  if (settings.isError) {
    return (
      <p role="alert" className={styles.error}>
        {settings.error.message}
      </p>
    )
  }
  const saved = settings.data
  const mode = draft.mode ?? saved.mode
  const topN = draft.top_n ?? String(saved.top_n)
  const lambda = draft.lambda ?? saved.lambda
  const cap = draft.sector_cap ?? String(saved.sector_cap)

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate(
      { mode, top_n: Number(topN), lambda, sector_cap: Number(cap) },
      { onSuccess: () => setDraft({}) },
    )
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Sector weight settings">
      <div className={styles.field}>
        <label htmlFor={modeId}>Mode</label>
        <NativeSelect id={modeId} value={mode} onChange={(event) => setDraft({ ...draft, mode: MODE_KEYS.find((key) => key === event.target.value) })}
        >
          {MODE_KEYS.map((key) => (
            <option key={key} value={key}>
              {MODES[key]}
            </option>
          ))}
        </NativeSelect>
      </div>
      <label className={styles.field}>
        <span>Top N sectors</span>
        <Input
          inputMode="numeric"
          className={styles.weight}
          value={topN}
          onChange={(event) => setDraft({ ...draft, top_n: event.target.value })}
        />
      </label>
      <label className={styles.field}>
        <span>λ (lambda)</span>
        <Input
          inputMode="decimal"
          className={styles.weight}
          value={lambda}
          onChange={(event) => setDraft({ ...draft, lambda: event.target.value })}
        />
      </label>
      <label className={styles.field}>
        <span>Sector cap, %</span>
        <Input
          inputMode="numeric"
          className={styles.weight}
          value={cap}
          onChange={(event) => setDraft({ ...draft, sector_cap: event.target.value })}
        />
      </label>
      <div className={styles.actions}>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save settings'}
        </Button>
      </div>
      <p className={`${styles.hint} ${styles.full}`}>
        N from 1 to 24 and the cap a whole percent from 5 to 100, both for concentrated only. λ from 0 to 2 with at
        most 2 decimal places. Benchmark tilt keeps each sector between {formatExact(saved.tilt_low)}× and{' '}
        {formatExact(saved.tilt_high)}× its Nifty 500 weight.
      </p>
      <p role="status" className={`${styles.hint} ${styles.full}`}>
        {save.isSuccess && 'Settings saved. The weights above use them.'}
      </p>
      {save.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}
