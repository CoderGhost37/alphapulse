import { useId, useState, type FormEvent } from 'react'
import { formatPeriod } from '../api/macro'
import {
  useFactorWeights,
  useResearchRun,
  useResearchRuns,
  useSetFactorWeights,
  useTakeResearchRun,
  type Factor,
  type FactorValue,
  type FactorWeights,
  type ResearchRun,
  type ResearchRunSummary,
  type ResearchRunTake,
  type RunFactor,
  type SectorScore,
  type TrendBase,
} from '../api/sectors'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { type Calculation, type CalculationStep, HowCalculated } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge } from '../components/StatusBadge'
import {
  formatCrore,
  formatExact,
  formatIstDate,
  formatIstDateTime,
  formatPercent,
  formatPoints,
  formatRatio,
  formatScore,
  formatZ,
} from '../lib/format'
import styles from './ScoresCard.module.css'
import { SectorRotationCard } from './SectorRotationCard'
import { SectorWeightsCard } from './SectorWeightsCard'
import { STAGES } from './stageLabels'

const SCALE_RULES: Record<NonNullable<RunFactor['scale_rule']>, string> = {
  mad: '1.4826 × the median absolute deviation',
  mean_ad: '1.253314 × the mean absolute deviation, because more than half the sectors sit on the median',
  per_sector: "the sector's own, from its history",
}

const OWN_SCALE_RULES: Record<'mad' | 'mean_ad', string> = {
  mad: '1.4826 × the median absolute deviation of those months',
  mean_ad: '1.253314 × their mean absolute deviation, because more than half of them sit on the median',
}

const MIN_HISTORY_MONTHS = 24

function stageSteps(sector: SectorScore): CalculationStep[] {
  const stage = sector.stage
  if (stage.value === null) return [{ description: 'Stage', result: stage.detail ?? '–' }]
  const week = formatIstDate(stage.week)
  const weeks = stage.weeks_above === 1 ? '1 week' : `${stage.weeks_above ?? 0} weeks`
  return [
    {
      description: `Stage: RS trend in the week to ${week}, the sector index over the Nifty 500 divided by its mean over 26 weeks`,
      result: formatRatio(stage.rs_trend),
    },
    { description: 'Stage: RS trend 4 weeks before', result: formatRatio(stage.rs_trend_before) },
    {
      description: 'Stage: RS momentum, the change in RS trend over 4 weeks',
      expression: `${formatRatio(stage.rs_trend)} − ${formatRatio(stage.rs_trend_before)}`,
      result: formatZ(stage.rs_momentum, 4),
    },
    { description: 'Stage: weeks in a row with an RS trend above 1', result: weeks },
    { description: `Stage: ${STAGES[stage.value].rule}`, result: STAGES[stage.value].name },
    {
      description: 'Early: starting or just started, with activity acceleration or earnings momentum above 0',
      result: sector.early ? 'Yes' : 'No',
    },
  ]
}

function formatRaw(factor: RunFactor, value: string | null): string {
  switch (factor.raw_unit) {
    case 'strength':
      return formatScore(value)
    case 'percentage_points':
      return formatPoints(value)
    case 'percent':
      return formatPercent(value, { signed: true })
    default: {
      const unknown: never = factor.raw_unit
      return unknown
    }
  }
}

function runLabel(run: ResearchRunSummary): string {
  return `${formatIstDateTime(run.taken_at)}${run.by_schedule ? ', monthly job' : ''}`
}

function trendBaseText(base: TrendBase): string {
  const trend = `${base.months}-month trend`
  if (!base.run) return `No ${trend}. ${base.detail ?? ''}`
  const at = formatIstDateTime(base.run.taken_at)
  if (base.detail) return `No ${trend} against the run of ${at}. ${base.detail}`
  return `The ${trend} is measured from the run of ${at}.`
}

function noZ(factor: RunFactor): string | null {
  const own = factor.z_kind === 'own_history'
  switch (factor.status) {
    case 'too_few':
      return own
        ? `${factor.name} has no Z in this run: no sector had ${MIN_HISTORY_MONTHS} months of its own history.`
        : `${factor.name} has no Z in this run: ${factor.values_count} of the sectors had a value, and a Z across sectors needs 5.`
    case 'no_spread':
      return own
        ? `${factor.name} has no Z in this run: every sector with a value had the same value in each month of its history.`
        : `${factor.name} has no Z in this run: every sector with a value had the same one.`
    case 'scored':
    case 'not_built':
      return null
    default: {
      const unknown: never = factor.status
      return unknown
    }
  }
}

type RelativeStrengthInputs = Extract<FactorValue['inputs'], { kind: 'relative_strength' }>

function relativeStrengthSteps(factor: RunFactor, value: FactorValue, inputs: RelativeStrengthInputs): CalculationStep[] {
  const percent = (rate: string | null) => formatPercent(rate, { signed: true, decimals: 4 })
  const points = (rate: string | null) => formatPoints(rate, 4)
  const excesses = inputs.windows.map((window) => window.excess)
  return [
    {
      description: inputs.cap_list_period_end
        ? `${factor.name}: Nifty 500 members, weighted by AMFI's average caps for the six months to ${formatIstDate(inputs.cap_list_period_end)}`
        : `${factor.name}: Nifty 500 members`,
      result: `${inputs.members} members; ${inputs.members_without_units} without a weight, ${inputs.members_without_closes} without a close`,
    },
    ...inputs.windows.map((window) => ({
      description: `${factor.name}: ${window.months}-month return from ${formatIstDate(window.start)} to ${formatIstDate(window.end)} over ${window.members_used} members, less the Nifty 500's from its closes of ${formatIstDate(window.benchmark_start)} and ${formatIstDate(window.benchmark_end)}`,
      expression:
        window.sector_return && window.benchmark_return
          ? `${percent(window.sector_return)} − ${percent(window.benchmark_return)}`
          : undefined,
      result: points(window.excess),
    })),
    ...(value.raw !== null && excesses.every((excess) => excess !== null)
      ? [
          {
            description: `${factor.name}: the mean of the excess returns`,
            expression: `(${excesses.map(points).join(' + ')}) ÷ ${excesses.length}`,
            result: points(value.raw),
          },
        ]
      : []),
  ]
}

type BreadthInputs = Extract<FactorValue['inputs'], { kind: 'breadth' }>

function breadthSteps(factor: RunFactor, value: FactorValue, inputs: BreadthInputs): CalculationStep[] {
  const percent = (rate: string | null) => formatPercent(rate, { decimals: 4 })
  const points = (rate: string | null) => formatPoints(rate, 4)
  const counted = {
    description: `${factor.name}: Nifty 500 members with a close and 200 daily closes up to it on both ${formatIstDate(inputs.day)} and ${formatIstDate(inputs.prior_day)}`,
    result: `${inputs.members_counted} of ${inputs.members} members counted`,
  }
  if (inputs.members_counted === 0) return [counted]
  return [
    counted,
    ...[
      { day: inputs.day, above: inputs.above_now, share: inputs.level },
      { day: inputs.prior_day, above: inputs.above_then, share: inputs.prior },
    ].map(({ day, above, share }) => ({
      description: `${factor.name}: share above their 200-day average on ${formatIstDate(day)}`,
      expression: `${above} of ${inputs.members_counted}`,
      result: percent(share),
    })),
    {
      description: `${factor.name}: the 1-month change`,
      expression: `${percent(inputs.level)} − ${percent(inputs.prior)}`,
      result: points(inputs.change),
    },
    ...(value.raw !== null
      ? [
          {
            description: `${factor.name}: the mean of the share now and its change`,
            expression: `(${percent(inputs.level)} + ${points(inputs.change)}) ÷ 2`,
            result: points(value.raw),
          },
        ]
      : []),
  ]
}

type EarningsInputs = Extract<FactorValue['inputs'], { kind: 'earnings_momentum' }>

function earningsSteps(factor: RunFactor, value: FactorValue, inputs: EarningsInputs): CalculationStep[] {
  const percent = (rate: string | null) => formatPercent(rate, { signed: true, decimals: 4 })
  const month = (start: string) => formatPeriod(start, { frequency: 'monthly', year_start_month: 1 })
  const counted = {
    description: `${factor.name}: Annual statements (interim), not trailing twelve months. Each Nifty 500 member's latest year against the year before, consolidated where it has both years`,
    result: `${inputs.members_counted} of ${inputs.members} members counted; ${inputs.members_stale} with a latest year over 18 months old, ${inputs.members_without_statements} without both years, ${inputs.standalone_used} standalone`,
  }
  if (inputs.members_counted === 0) return [counted]
  return [
    counted,
    {
      description: `${factor.name}: latest years ending`,
      result: inputs.latest_years.map((year) => `${month(year.month)} (${year.companies})`).join(', '),
    },
    {
      description: `${factor.name}: growth of the counted members' summed revenue`,
      expression: `${formatCrore(inputs.revenue_now)} ÷ ${formatCrore(inputs.revenue_prior)} − 1`,
      result: percent(inputs.revenue_growth),
    },
    {
      description: `${factor.name}: growth of their summed net profit`,
      expression: `${formatCrore(inputs.net_profit_now)} ÷ ${formatCrore(inputs.net_profit_prior)} − 1`,
      result: percent(inputs.profit_growth),
    },
    ...(value.raw !== null
      ? [
          {
            description: `${factor.name}: the mean of the two`,
            expression: `(${percent(inputs.revenue_growth)} + ${percent(inputs.profit_growth)}) ÷ 2`,
            result: percent(value.raw),
          },
        ]
      : []),
  ]
}

type ValuationInputs = Extract<FactorValue['inputs'], { kind: 'valuation' }>

function ownScaleRule(inputs: ValuationInputs): string {
  const rule = inputs.scale_rule
  return rule === 'mad' || rule === 'mean_ad' ? OWN_SCALE_RULES[rule] : '–'
}

function valuationSteps(factor: RunFactor, inputs: ValuationInputs): CalculationStep[] {
  const percent = (rate: string | null, decimals = 4) => formatPercent(rate, { decimals })
  const month = (day: string) => formatPeriod(day, { frequency: 'monthly', year_start_month: 1 })
  const set = {
    description: `${factor.name}: Own history, ${inputs.months} months (interim). The same Nifty 500 members at every month end: those with a weight, a close and a known net profit at each`,
    result: `${inputs.set_size} members in the set; ${inputs.members_excluded} with a weight left out, ${inputs.members - inputs.members_with_units} without a weight`,
  }
  if (!inputs.last_month || !inputs.first_month) return [set]
  const before = inputs.months - 1
  return [
    set,
    {
      description: `${factor.name}: earnings yield at ${formatIstDate(inputs.last_month)}, the set's net profit for its latest year known by then over its market cap`,
      expression: `${formatCrore(inputs.net_profit_now)} ÷ ${formatCrore(inputs.market_cap_now)}`,
      result: percent(inputs.earnings_yield_now),
    },
    {
      description: `${factor.name}: earnings yield at each month end, ${month(inputs.last_month)} back to ${month(inputs.first_month)}`,
      result: inputs.series
        .map((point) => `${month(point.month_end)} ${percent(point.earnings_yield, 2)}`)
        .join(', '),
    },
    {
      description: `${factor.name}: center, the median of the ${before} months before ${month(inputs.last_month)}`,
      result: percent(inputs.center),
    },
    {
      description: `${factor.name}: scale, ${ownScaleRule(inputs)}`,
      result: inputs.scale === null ? '–' : formatExact(inputs.scale),
    },
  ]
}

function zBasis(factor: RunFactor, value: FactorValue): string {
  const inputs = value.inputs
  if (inputs.kind === 'valuation') {
    return `Center is the median of the sector's own months before; scale is ${ownScaleRule(inputs)}`
  }
  return `Center is the median across sectors; scale is ${factor.scale_rule ? SCALE_RULES[factor.scale_rule] : '–'}`
}

function inputSteps(factor: RunFactor, value: FactorValue): CalculationStep[] {
  const inputs = value.inputs
  if (inputs.kind === 'valuation') return valuationSteps(factor, inputs)
  if (inputs.kind === 'earnings_momentum') return earningsSteps(factor, value, inputs)
  if (inputs.kind === 'relative_strength') return relativeStrengthSteps(factor, value, inputs)
  if (inputs.kind === 'breadth') return breadthSteps(factor, value, inputs)
  if (inputs.kind === 'macro_tailwind') {
    if (inputs.terms.length === 0) {
      return [{ description: `${factor.name}: themes`, result: 'No active theme moves this sector' }]
    }
    return inputs.terms.map((term) => ({
      description: `${factor.name}: theme “${term.title}”, strength × exposure`,
      expression: `${formatScore(term.counted_strength)} × ${formatScore(String(term.exposure))}`,
      result: formatScore(term.contribution),
    }))
  }
  const series = inputs.series
  if (!series) return [{ description: `${factor.name}: series`, result: 'None chosen' }]
  const period = (start: string) => formatPeriod(start, series)
  return [
    {
      description: `${factor.name}: series ${series.name}`,
      result: inputs.latest_period ? `Latest ${period(inputs.latest_period)}` : 'No values',
    },
    ...inputs.terms.map((term) => ({
      description: `${factor.name}: growth in ${period(term.period)} on ${period(term.year_ago)}`,
      result: formatPercent(term.growth, { signed: true }),
    })),
    ...(inputs.recent_growth && inputs.trailing_growth
      ? [
          {
            description: `${factor.name}: 3-month minus 12-month average growth`,
            expression: `${formatPercent(inputs.recent_growth, { signed: true })} − ${formatPercent(inputs.trailing_growth, { signed: true })}`,
            result: formatRaw(factor, value.raw),
          },
        ]
      : []),
  ]
}

function valueSteps(factor: RunFactor, value: FactorValue, weightUsed: string): CalculationStep[] {
  const steps = inputSteps(factor, value)
  if (value.status !== 'scored') {
    return [...steps, { description: `${factor.name}: not in the composite`, result: value.detail ?? '–' }]
  }
  const clipped = value.clipped_from ? `, clipped at ±3 from ${formatZ(value.clipped_from, 4)}` : ''
  return [
    ...steps,
    {
      description: `${factor.name}: Z = (raw − center) ÷ scale${clipped}. ${zBasis(factor, value)}`,
      expression: `(${formatExact(value.raw)} − ${formatExact(value.center)}) ÷ ${formatExact(value.scale)}`,
      result: formatZ(value.z, 4),
    },
    {
      description: `${factor.name}: contribution = weight × Z ÷ weight used`,
      expression: `${formatExact(factor.weight)} × ${formatZ(value.z, 4)} ÷ ${formatExact(weightUsed)}`,
      result: formatZ(value.contribution, 4),
    },
  ]
}

function calculation(run: ResearchRun, sector: SectorScore): Calculation {
  const built = run.factors.filter((factor) => factor.built)
  const pairs = built.flatMap((factor) => {
    const value = sector.values.find((candidate) => candidate.factor === factor.factor)
    return value ? [{ factor, value }] : []
  })
  const contributions = pairs.filter(({ value }) => value.contribution !== null)
  return {
    title: `${sector.sector_name}: composite score`,
    result: { label: 'Composite', value: formatZ(sector.composite, 4) },
    formula:
      'Z = (raw − center) ÷ scale, clipped at ±3; contribution = weight × Z ÷ the weights of the factors with a Z; composite = the sum of the contributions',
    inputs: pairs.map(({ factor, value }) => ({
      name: factor.name,
      value: formatRaw(factor, value.raw),
      source: `Weight ${formatExact(factor.weight)}`,
      asOf: run.run.taken_at,
      stale: value.status === 'skipped',
    })),
    steps: [
      ...pairs.flatMap(({ factor, value }) => valueSteps(factor, value, sector.weight_used)),
      {
        description: 'Composite: the sum of the contributions',
        expression: contributions.map(({ value }) => formatZ(value.contribution, 4)).join(' + ') || undefined,
        result: formatZ(sector.composite, 4),
      },
      ...stageSteps(sector),
    ],
  }
}

function takenText(taken: ResearchRunTake): string {
  const at = formatIstDateTime(taken.result.run.taken_at)
  switch (taken.outcome) {
    case 'taken':
      return `Took a run at ${at}.`
    case 'unchanged':
      return `Nothing changed since the run of ${at}, so no new run was taken.`
    default: {
      const unknown: never = taken.outcome
      return unknown
    }
  }
}

interface Selection {
  run: number
  against: number | null
}

export function ScoresCard() {
  const runs = useResearchRuns()
  const take = useTakeResearchRun()
  const [chosen, setChosen] = useState<Selection | null>(null)
  const runId = useId()
  const againstId = useId()
  const list = runs.data ?? []
  const selection: Selection | null =
    chosen ?? (list[0] ? { run: list[0].id, against: list[1]?.id ?? null } : null)
  const run = useResearchRun(selection?.run ?? null, selection?.against ?? null)

  function chooseRun(id: number) {
    const index = list.findIndex((candidate) => candidate.id === id)
    setChosen({ run: id, against: list[index + 1]?.id ?? null })
  }

  return (
    <>
      <Card
        title="Sector scores"
        description="A run snapshots every built factor for every sector: a robust Z-score across sectors (valuation against the sector's own history), clipped at ±3, and the weighted composite. Stored runs never change, so they can be compared. The monthly job takes one on the first weekend. Stage says whether a sector's move against the Nifty 500 has started, as of the latest Friday; Early marks a sector starting to turn that activity or earnings back."
        actions={
          <Button
            variant="primary"
            disabled={take.isPending}
            onClick={() =>
              take.mutate(undefined, {
                onSuccess: (taken) =>
                  setChosen({ run: taken.result.run.id, against: taken.result.against?.id ?? null }),
              })
            }
          >
            {take.isPending ? 'Taking…' : 'Take a run now'}
          </Button>
        }
      >
        <p role="status" className={styles.hint}>
          {take.data && takenText(take.data)}
        </p>
        {take.isError && (
          <p role="alert" className={styles.error}>
            {take.error.message}
          </p>
        )}
        {runs.isPending && <LoadingSkeleton shapes={['table']}>Loading the research runs.</LoadingSkeleton>}
        {runs.isError && (
          <p role="alert" className={styles.error}>
            {runs.error.message}
          </p>
        )}
        {runs.data && list.length === 0 && <p className={styles.hint}>No run yet. Take one to start the record.</p>}
        {selection && list.length > 0 && (
          <div className={styles.form}>
            <div className={styles.field}>
              <label htmlFor={runId}>Run</label>
              <NativeSelect id={runId} value={selection.run} onChange={(event) => chooseRun(Number(event.target.value))}>
                {list.map((candidate) => (
                  <option key={candidate.id} value={candidate.id}>
                    {runLabel(candidate)}
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className={styles.field}>
              <label htmlFor={againstId}>Compare with</label>
              <NativeSelect
                id={againstId}
                value={selection.against ?? ''}
                onChange={(event) =>
                  setChosen({ run: selection.run, against: event.target.value === '' ? null : Number(event.target.value) })
                }
              >
                <option value="">No comparison</option>
                {list
                  .filter((candidate) => candidate.id !== selection.run)
                  .map((candidate) => (
                    <option key={candidate.id} value={candidate.id}>
                      {runLabel(candidate)}
                    </option>
                  ))}
              </NativeSelect>
            </div>
          </div>
        )}
        {run.isLoading && <LoadingSkeleton shapes={['table']}>Loading the sector scores.</LoadingSkeleton>}
        {run.isError && (
          <p role="alert" className={styles.error}>
            {run.error.message}
          </p>
        )}
        {run.data && <RunTable run={run.data} />}
        <WeightsForm />
      </Card>
      <SectorRotationCard run={run.data} />
      <SectorWeightsCard run={run.data} />
    </>
  )
}

function RunTable({ run }: { run: ResearchRun }) {
  const built = run.factors.filter((factor) => factor.built)
  const unbuilt = run.factors.filter((factor) => !factor.built)
  const zColumns: Column<SectorScore>[] = built.map((factor) => ({
    id: factor.factor,
    header: `${factor.name} Z`,
    numeric: true,
    cell: (sector) => formatZ(sector.values.find((value) => value.factor === factor.factor)?.z),
  }))
  const columns: readonly Column<SectorScore>[] = [
    { id: 'sector', header: 'Sector', cell: (sector) => sector.sector_name },
    ...zColumns,
    { id: 'composite', header: 'Composite', numeric: true, cell: (sector) => formatZ(sector.composite) },
    {
      id: 'change',
      header: 'Change',
      numeric: true,
      cell: (sector) => (sector.composite_change === null ? '–' : <Change kind="z" value={sector.composite_change} />),
    },
    {
      id: 'trend_1m',
      header: '1-month trend',
      numeric: true,
      cell: (sector) => (sector.trend_1m.value === null ? '–' : <Change kind="z" value={sector.trend_1m.value} />),
    },
    {
      id: 'trend_3m',
      header: '3-month trend',
      numeric: true,
      cell: (sector) => (sector.trend_3m.value === null ? '–' : <Change kind="z" value={sector.trend_3m.value} />),
    },
    {
      id: 'stage',
      header: 'Stage',
      cell: (sector) => (
        <span className={styles.factors}>
          {sector.stage.value === null ? '–' : STAGES[sector.stage.value].name}
          {sector.early && <StatusBadge status="ok" label="Early" />}
        </span>
      ),
    },
    {
      id: 'factors',
      header: 'Factors',
      cell: (sector) => (
        <span className={styles.factors}>
          {sector.factors_used} of {run.run.factors_total} factors
          {sector.partial && <StatusBadge status="warning" label="Partial" />}
        </span>
      ),
    },
    {
      id: 'how',
      header: 'Calculation',
      cell: (sector) => <HowCalculated calculation={calculation(run, sector)} />,
    },
  ]
  const notes = built.map(noZ).filter((note): note is string => note !== null)
  return (
    <>
      {run.weights_changed && (
        <p className={styles.note}>The compared run used other weights, so its composites are not like for like.</p>
      )}
      {notes.map((note) => (
        <p key={note} className={styles.note}>
          {note}
        </p>
      ))}
      <DataTable
        caption="Sector scores"
        columns={columns}
        rows={run.sectors}
        rowKey={(sector) => sector.sector_code}
      />
      <p className={styles.hint}>
        {trendBaseText(run.trend_base_1m)} {trendBaseText(run.trend_base_3m)}
      </p>
      {unbuilt.length > 0 && (
        <p className={styles.hint}>
          Not built yet: {unbuilt.map((factor) => factor.name).join(', ')}. Each joins the composite once it is built.
        </p>
      )}
    </>
  )
}

function WeightsForm() {
  const weights = useFactorWeights()
  const save = useSetFactorWeights()
  const [draft, setDraft] = useState<Partial<Record<Factor, string>>>({})

  if (weights.isPending) return <LoadingSkeleton shapes={['form']}>Loading the factor weights.</LoadingSkeleton>
  if (weights.isError) {
    return (
      <p role="alert" className={styles.error}>
        {weights.error.message}
      </p>
    )
  }
  const saved = weights.data
  const value = (factor: Factor) => draft[factor] ?? saved.factors.find((item) => item.factor === factor)?.weight ?? ''

  function submit(event: FormEvent<HTMLFormElement>, current: FactorWeights) {
    event.preventDefault()
    const body = Object.fromEntries(current.factors.map((item) => [item.factor, value(item.factor)]))
    save.mutate(body, { onSuccess: () => setDraft({}) })
  }

  return (
    <form className={styles.form} onSubmit={(event) => submit(event, saved)} aria-label="Factor weights">
      <p className={`${styles.hint} ${styles.full}`}>
        Weights from 0 to 10, with at most 2 decimal places. A factor weighted 0 is left out. The next run uses
        these; runs already taken keep theirs.
      </p>
      {saved.factors.map((item) => (
        <label key={item.factor} className={styles.field}>
          <span>
            {item.name}
            {!item.built && ' (not built yet)'}
          </span>
          <Input
            inputMode="decimal"
            className={styles.weight}
            value={value(item.factor)}
            onChange={(event) => setDraft({ ...draft, [item.factor]: event.target.value })}
          />
        </label>
      ))}
      <div className={styles.actions}>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save weights'}
        </Button>
      </div>
      <p role="status" className={`${styles.hint} ${styles.full}`}>
        {save.isSuccess && 'Weights saved. The next run uses them.'}
      </p>
      {save.isError && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}
