import { useId, useMemo, useState, type FormEvent } from 'react'
import { useEtfs, useTrackEtf, useUntrackEtf, type Etf, type TrackedClass } from '../api/instruments'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { formatIstDate, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './Settings.module.css'

const SEARCH_LIMIT = 20
const CLASS_NAMES: Record<TrackedClass, string> = { gold: 'Gold', silver: 'Silver' }
const BARS_NEXT_RUN = 'Bars arrive with the next daily bars run.'

function bars(row: Etf): string {
  if (!row.bars) return row.listed ? BARS_NEXT_RUN : 'No bars stored.'
  const { sessions, first_day, last_day } = row.bars
  return `${formatQuantity(String(sessions))} sessions, ${formatIstDate(first_day)} to ${formatIstDate(last_day)}`
}

function className(row: Etf): string {
  return row.asset_class === 'gold' || row.asset_class === 'silver' ? CLASS_NAMES[row.asset_class] : ''
}

export function EtfsCard() {
  const etfs = useEtfs()
  const untrack = useUntrackEtf()
  const tracked = useMemo(() => (etfs.data ?? []).filter((row) => row.tracked_at), [etfs.data])

  const columns: readonly Column<Etf>[] = [
    {
      id: 'etf',
      header: 'ETF',
      cell: (row) => (
        <span className={styles.wrap}>
          {row.symbol}
          <span className={styles.hint}>
            {row.name}. ISIN {row.isin}.{!row.listed && ' Upstox no longer lists it, so no new bars arrive.'}
          </span>
        </span>
      ),
    },
    { id: 'class', header: 'Class', cell: className },
    { id: 'bars', header: 'Daily bars', cell: (row) => <span className={styles.wrap}>{bars(row)}</span> },
    { id: 'since', header: 'Tracked since', cell: (row) => formatIstDateTime(row.tracked_at) },
    {
      id: 'untrack',
      header: '',
      cell: (row) => (
        <Button
          variant="ghost"
          disabled={untrack.isPending}
          onClick={() => untrack.mutate(row.isin)}
          aria-label={`Untrack ${row.symbol}`}
        >
          Untrack
        </Button>
      ),
    },
  ]

  return (
    <Card
      title="Gold and silver ETFs"
      description="Upstox does not say which ETFs hold gold or silver, so you mark each one and its class. The daily bars job fetches a tracked ETF from its next run, back to 2000. Untracking keeps its bars."
    >
      {etfs.isError && (
        <p role="alert" className={styles.error}>
          {etfs.error.message}
        </p>
      )}
      {etfs.isPending && <LoadingSkeleton shapes={['table']}>Loading the ETFs.</LoadingSkeleton>}
      {etfs.data && (
        <DataTable
          caption="Tracked ETFs"
          columns={columns}
          rows={tracked}
          rowKey={(row) => row.isin}
          stacked
          empty={<p className={styles.hint}>No ETF is tracked yet.</p>}
        />
      )}
      {untrack.error && (
        <p role="alert" className={styles.error}>
          {untrack.error.message}
        </p>
      )}
      {etfs.data && <TrackForm etfs={etfs.data} />}
    </Card>
  )
}

function TrackForm({ etfs }: { etfs: Etf[] }) {
  const [query, setQuery] = useState('')
  const [chosen, setChosen] = useState<Etf | null>(null)
  const [assetClass, setAssetClass] = useState<TrackedClass | ''>('')
  const [done, setDone] = useState('')
  const track = useTrackEtf()
  const searchId = useId()
  const classId = useId()
  const wanted = query.trim().toLowerCase()

  const matches = useMemo(() => {
    if (!wanted) return []
    return etfs.filter(
      (row) =>
        row.listed && !row.tracked_at && (row.symbol.toLowerCase().includes(wanted) || row.name.toLowerCase().includes(wanted)),
    )
  }, [etfs, wanted])

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!chosen || !assetClass) return
    track.mutate(
      { isin: chosen.isin, asset_class: assetClass },
      {
        onSuccess: () => {
          setDone(`${chosen.symbol} is tracked as a ${CLASS_NAMES[assetClass].toLowerCase()} ETF. ${BARS_NEXT_RUN}`)
          setChosen(null)
          setQuery('')
          setAssetClass('')
        },
      },
    )
  }

  return (
    <form className={styles.sheetForm} onSubmit={submit} aria-label="Track an ETF">
      <label className={styles.field} htmlFor={searchId}>
        <span>Symbol or name of a listed fund unit</span>
        <Input
          id={searchId}
          type="search"
          value={query}
          autoComplete="off"
          onChange={(event) => {
            setQuery(event.target.value)
            setDone('')
          }}
        />
      </label>
      {wanted && (
        <>
          <p className={styles.hint} role="status">
            {matches.length === 0
              ? 'No untracked fund unit matches.'
              : `${matches.length} ${matches.length === 1 ? 'fund unit matches' : 'fund units match'}${matches.length > SEARCH_LIMIT ? `, the first ${SEARCH_LIMIT} shown` : ''}.`}
          </p>
          <ul className={styles.results} aria-label="Matching fund units">
            {matches.slice(0, SEARCH_LIMIT).map((row) => (
              <li key={row.isin}>
                <button
                  type="button"
                  className={styles.result}
                  aria-pressed={chosen?.isin === row.isin}
                  onClick={() => setChosen(row)}
                >
                  <span>{row.name}</span>
                  <span className={styles.codes}>
                    {row.symbol} · {row.isin}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
      <p className={styles.hint} aria-live="polite">
        {chosen ? `Tracking ${chosen.symbol}.` : 'Pick a fund unit from the matches.'}
      </p>
      <label className={styles.field} htmlFor={classId}>
        <span>What it holds</span>
        <NativeSelect
          id={classId}
          value={assetClass}
          required
          onChange={(event) => setAssetClass(event.target.value === 'gold' || event.target.value === 'silver' ? event.target.value : '')}
        >
          <option value="">Choose gold or silver</option>
          <option value="gold">Gold</option>
          <option value="silver">Silver</option>
        </NativeSelect>
      </label>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={!chosen || !assetClass || track.isPending}>
          {track.isPending ? 'Tracking…' : 'Track ETF'}
        </Button>
      </div>
      {track.error && (
        <p role="alert" className={styles.error}>
          {track.error.message}
        </p>
      )}
      <p role="status" className={styles.hint}>
        {done}
      </p>
    </form>
  )
}
