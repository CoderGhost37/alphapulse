import { useState, type FormEvent } from 'react'
import { formatPeriod } from '../api/macro'
import {
  useActivity,
  useActivitySeries,
  useRemoveActivitySeries,
  useSetActivitySeries,
  type SectorActivity,
} from '../api/sectors'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { type Calculation, HowCalculated } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { formatPercent, formatPoints, formatQuantity } from '../lib/format'
import styles from './ActivityCard.module.css'

function calculation(sector: SectorActivity, asOf: string): Calculation | null {
  const series = sector.choice?.series
  if (!series || sector.acceleration == null || sector.latest_period == null) return null
  const period = (start: string) => formatPeriod(start, series)
  const level = (value: string) => formatQuantity(value, { decimals: 2 })
  const recent = sector.terms.slice(0, sector.recent_periods)
  return {
    title: `${sector.sector_name}: activity acceleration`,
    result: { label: 'Acceleration', value: formatPoints(sector.acceleration) },
    formula:
      'growth = (value ÷ value a year earlier − 1) × 100; acceleration = average growth over the latest 3 months − average growth over the latest 12',
    inputs: [
      { name: 'Series', value: series.name, source: 'MOSPI', asOf },
      { name: 'Latest period', value: period(sector.latest_period), source: series.unit, asOf },
    ],
    steps: [
      ...sector.terms.map((term) => ({
        description: `Growth in ${period(term.period)} on ${period(term.year_ago)}`,
        expression: `(${level(term.value)} ÷ ${level(term.year_ago_value)} − 1) × 100`,
        result: formatPercent(term.growth, { signed: true }),
      })),
      {
        description: `Average growth over 3 months (${recent.map((term) => period(term.period)).join(', ')})`,
        result: formatPercent(sector.recent_growth, { signed: true }),
      },
      {
        description: `Average growth over 12 months (${sector.terms.length} periods)`,
        result: formatPercent(sector.trailing_growth, { signed: true }),
      },
      {
        description: 'Acceleration: the 3-month average minus the 12-month average',
        expression: `${formatPercent(sector.recent_growth, { signed: true })} − ${formatPercent(sector.trailing_growth, { signed: true })}`,
        result: formatPoints(sector.acceleration),
      },
    ],
  }
}

function SeriesCell({ sector }: { sector: SectorActivity }) {
  const series = sector.choice?.series
  if (!series) return <span className={styles.hint}>No series chosen</span>
  return (
    <>
      {series.name}
      <span className={styles.hint}>
        {sector.latest_period ? `Latest ${formatPeriod(sector.latest_period, series)}` : 'No values yet'}
        {sector.status !== 'measured' && sector.detail ? `. ${sector.detail}` : ''}
      </span>
    </>
  )
}

export function ActivityCard() {
  const activity = useActivity()
  const asOf = activity.data?.as_of ?? ''
  const columns: readonly Column<SectorActivity>[] = [
    { id: 'sector', header: 'Sector', cell: (sector) => sector.sector_name },
    { id: 'series', header: 'Series', cell: (sector) => <SeriesCell sector={sector} /> },
    {
      id: 'recent',
      header: '3-month growth',
      numeric: true,
      cell: (sector) => formatPercent(sector.recent_growth, { signed: true }),
    },
    {
      id: 'trailing',
      header: '12-month growth',
      numeric: true,
      cell: (sector) => formatPercent(sector.trailing_growth, { signed: true }),
    },
    { id: 'acceleration', header: 'Acceleration', numeric: true, cell: (sector) => formatPoints(sector.acceleration) },
    {
      id: 'how',
      header: 'Calculation',
      cell: (sector) => {
        const found = calculation(sector, asOf)
        return found ? <HowCalculated calculation={found} /> : null
      },
    },
  ]
  return (
    <Card
      title="Activity acceleration by sector"
      description="Average growth on a year earlier over the latest 3 months, minus that over the latest 12, from the official series you chose for each sector. A sector with no series, or without every value the 12 months need, skips this factor."
    >
      {activity.isPending && <LoadingSkeleton shapes={['chart']}>Loading activity acceleration.</LoadingSkeleton>}
      {activity.isError && (
        <p role="alert" className={styles.error}>
          {activity.error.message}
        </p>
      )}
      {activity.data && (
        <>
          <DataTable
            caption="Activity acceleration by sector"
            columns={columns}
            rows={activity.data.sectors}
            rowKey={(sector) => sector.sector_code}
          />
          <ChooseSeries sectors={activity.data.sectors} />
        </>
      )}
    </Card>
  )
}

function ChooseSeries({ sectors }: { sectors: readonly SectorActivity[] }) {
  const series = useActivitySeries()
  const set = useSetActivitySeries()
  const remove = useRemoveActivitySeries()
  const [sectorCode, setSectorCode] = useState('')
  const [seriesId, setSeriesId] = useState('')
  const [reason, setReason] = useState('')
  const sector = sectors.find((candidate) => candidate.sector_code === sectorCode)
  const suggested = sector?.suggestion?.series ?? null
  const ready = series.data !== undefined && sectorCode !== '' && seriesId !== '' && reason.trim() !== ''
  const busy = set.isPending || remove.isPending

  function chooseSector(code: string) {
    setSectorCode(code)
    set.reset()
    remove.reset()
    const found = sectors.find((candidate) => candidate.sector_code === code)
    setSeriesId(found?.choice ? String(found.choice.series.id) : '')
    setReason(found?.choice?.reason ?? '')
  }

  function applySuggestion() {
    if (!suggested || !sector?.suggestion) return
    setSeriesId(String(suggested.id))
    setReason(sector.suggestion.reason)
  }

  function clear() {
    setSectorCode('')
    setSeriesId('')
    setReason('')
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ready) return
    remove.reset()
    set.mutate({ sectorCode, seriesId: Number(seriesId), reason }, { onSuccess: clear })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Choose an activity series">
      <label className={styles.field}>
        <span>Sector to measure</span>
        <NativeSelect value={sectorCode} onChange={(event) => chooseSector(event.target.value)}>
          <option value="">Choose a sector</option>
          {sectors.map((candidate) => (
            <option key={candidate.sector_code} value={candidate.sector_code}>
              {candidate.sector_name}
            </option>
          ))}
        </NativeSelect>
      </label>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Series</span>
        <NativeSelect value={seriesId} onChange={(event) => setSeriesId(event.target.value)} disabled={!series.data}>
          <option value="">Choose a series</option>
          {(series.data ?? []).map((candidate) => (
            <option key={candidate.id} value={candidate.id}>
              {candidate.name}
            </option>
          ))}
        </NativeSelect>
      </label>
      <label className={`${styles.field} ${styles.wide}`}>
        <span>Reason</span>
        <Input type="text" maxLength={300} value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!ready || busy}>
          {set.isPending ? 'Saving…' : sector?.choice ? 'Replace series' : 'Save series'}
        </Button>
        {sector?.choice && (
          <Button disabled={busy} onClick={() => {
              set.reset()
              remove.mutate(sectorCode, { onSuccess: clear })
            }}>
            {remove.isPending ? 'Removing…' : 'Remove series'}
          </Button>
        )}
      </div>
      {sector?.suggestion && (
        <p className={`${styles.hint} ${styles.full}`}>
          Suggested: {suggested ? suggested.name : 'a series its MOSPI job has not stored yet'}.{' '}
          {sector.suggestion.reason}{' '}
          {suggested && suggested.id !== sector.choice?.series.id && (
            <Button variant="ghost" onClick={applySuggestion}>
              Use suggestion
            </Button>
          )}
        </p>
      )}
      {series.isError && <p className={`${styles.error} ${styles.full}`}>{series.error.message}</p>}
      {(set.error ?? remove.error) && (
        <p role="alert" className={`${styles.error} ${styles.full}`}>
          {(set.error ?? remove.error)?.message}
        </p>
      )}
    </form>
  )
}
