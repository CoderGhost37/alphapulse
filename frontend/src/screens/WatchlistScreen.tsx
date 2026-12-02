import Big from 'big.js'
import { useId, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import { useShownPrice } from '../api/live'
import {
  useAddToWatchlist,
  useEditWatchlistEntry,
  useRemoveFromWatchlist,
  useWatchable,
  useWatchlist,
  type Indicator,
  type PriceChange,
  type Prices,
  type Watchable,
  type WatchlistBook,
  type WatchlistRow,
} from '../api/watchlist'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { type Calculation, CalculationDrawer, type CalculationStep } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge } from '../components/StatusBadge'
import { formatExact, formatInr, formatIstDate, formatPercent, formatRatio } from '../lib/format'
import { isStale, oneDay, shownLabel } from '../lib/shownPrice'
import { ArrivesWith } from './ArrivesWith'
import styles from './WatchlistScreen.module.css'
import { STATE_NAMES } from './candidateLabels'

const BOOKS: Record<WatchlistBook, { title: string; hint: string }> = {
  long_term: { title: 'Long-term book', hint: 'Names you would hold for years. Candidates join here.' },
  short_term: { title: 'Short-term book', hint: 'Names you would trade with a stop.' },
}
const BOOK_ORDER: readonly WatchlistBook[] = ['long_term', 'short_term']
const SOURCE = 'Stored Upstox daily bars'
const SEARCH_LIMIT = 12
const NOTE_LENGTH = 500
const BARS_NEXT_RUN = 'Bars arrive with the next daily bars run.'
const ASSET_CLASS_NAMES: Record<WatchlistRow['asset_class'], string> = { equity: 'Equity', gold: 'Gold ETF', silver: 'Silver ETF' }

const STOPS = [{ item: 28, what: 'stop and trailing-stop suggestions for the short-term book, from the same feed' }]

type ChangeKey = 'change_1d' | 'change_1m' | 'change_3m'
type IndicatorKey = 'rsi_14' | 'atr_14' | 'ema_50' | 'ema_200'
type SortId =
  | 'company'
  | 'close'
  | ChangeKey
  | 'from_high'
  | 'from_low'
  | IndicatorKey

const CHANGES: readonly { key: ChangeKey; header: string; span: string }[] = [
  { key: 'change_1d', header: '1 day', span: '1 day' },
  { key: 'change_1m', header: '1 month', span: '1 month' },
  { key: 'change_3m', header: '3 months', span: '3 months' },
]

function label(row: WatchlistRow): string {
  return row.symbol ?? row.name
}

/** What a column sorts by. Missing values sort last whichever way the column runs. */
function sortValue(row: WatchlistRow, by: SortId): Big | string | null {
  const prices = row.prices
  if (by === 'company') return label(row).toLowerCase()
  if (!prices) return null
  const decimal = (value: string | null) => (value === null ? null : new Big(value))
  switch (by) {
    case 'close':
      return decimal(prices.close)
    case 'from_high':
      return decimal(prices.range_52w.from_high)
    case 'from_low':
      return decimal(prices.range_52w.from_low)
    case 'rsi_14':
      return decimal(prices.rsi_14.value)
    case 'atr_14':
    case 'ema_50':
    case 'ema_200':
      return decimal(prices[by].relative)
    default:
      return decimal(prices[by].percent)
  }
}

function sorted(rows: readonly WatchlistRow[], by: SortId, descending: boolean): WatchlistRow[] {
  return [...rows].sort((a, b) => {
    const left = sortValue(a, by)
    const right = sortValue(b, by)
    if (left === null || right === null) return left === right ? 0 : left === null ? 1 : -1
    const order =
      typeof left === 'string' || typeof right === 'string'
        ? String(left).localeCompare(String(right))
        : left.cmp(right)
    return descending ? -order : order
  })
}

function closeInput(prices: Prices) {
  return { name: `Close on ${formatIstDate(prices.day)}`, value: formatInr(prices.close), source: SOURCE, asOf: prices.day }
}

function missingCalculation(title: string, name: string, reason: string): Calculation {
  return {
    title,
    result: { label: name, value: 'No value' },
    formula: 'Not computed: the stored bars do not allow it.',
    inputs: [],
    steps: [{ description: reason, result: 'No value' }],
  }
}

function changeCalculation(row: WatchlistRow, prices: Prices, change: PriceChange, span: string): Calculation {
  const title = `Change over ${span}`
  if (change.percent === null || change.base_day === null || change.base_close === null) {
    return missingCalculation(title, label(row), change.reason ?? 'No value.')
  }
  const result = formatPercent(change.percent, { signed: true })
  return {
    title,
    result: { label: `${label(row)}, ${span} to ${formatIstDate(prices.day)}`, value: result },
    formula: '(close − close then) ÷ close then × 100',
    inputs: [
      closeInput(prices),
      { name: `Close on ${formatIstDate(change.base_day)}`, value: formatInr(change.base_close), source: SOURCE, asOf: change.base_day },
    ],
    steps: [
      {
        description:
          change.wanted === change.base_day
            ? `Close then is the close on ${formatIstDate(change.base_day)}.`
            : `Close then is the last session on or up to 7 days before ${formatIstDate(change.wanted)}: ${formatIstDate(change.base_day)}.`,
        expression: `(${formatInr(prices.close)} − ${formatInr(change.base_close)}) ÷ ${formatInr(change.base_close)} × 100`,
        result,
      },
    ],
  }
}

function rangeCalculation(row: WatchlistRow, prices: Prices, side: 'high' | 'low'): Calculation {
  const span = prices.range_52w
  const level = side === 'high' ? span.high : span.low
  const day = side === 'high' ? span.high_day : span.low_day
  const distance = side === 'high' ? span.from_high : span.from_low
  const result = formatPercent(distance, { signed: true })
  return {
    title: `Distance from the 52-week ${side}`,
    result: { label: `${label(row)} on ${formatIstDate(prices.day)}`, value: result },
    formula: `(close − 52-week ${side}) ÷ 52-week ${side} × 100. The ${side} is the ${side === 'high' ? 'highest high' : 'lowest low'} of the sessions after the day a year before the latest close.`,
    inputs: [
      closeInput(prices),
      { name: `52-week ${side}, ${formatIstDate(day)}`, value: formatInr(level), source: SOURCE, asOf: day },
      {
        name: 'Window',
        value: `${span.sessions} sessions after ${formatIstDate(span.since)}`,
        source: span.partial ? `${SOURCE}, which start ${formatIstDate(prices.first_day)}` : SOURCE,
        asOf: prices.day,
      },
    ],
    steps: [
      {
        description: `Against the 52-week ${side}`,
        expression: `(${formatInr(prices.close)} − ${formatInr(level)}) ÷ ${formatInr(level)} × 100`,
        result,
      },
    ],
  }
}

function stepFigures(values: Record<string, string | null>): string {
  return Object.entries(values)
    .map(([name, value]) => {
      const shown = value === null ? '–' : /^-?\d+$/.test(value) ? formatExact(value) : formatRatio(value)
      return `${name.replaceAll('_', ' ')} ${shown}`
    })
    .join(' · ')
}

function indicatorText(key: IndicatorKey, indicator: Indicator): string {
  if (key === 'rsi_14') return formatRatio(indicator.value, 2)
  return formatPercent(indicator.relative, { signed: key !== 'atr_14' })
}

function indicatorCalculation(row: WatchlistRow, prices: Prices, key: IndicatorKey): Calculation {
  const indicator = prices[key]
  const working = indicator.working
  const name = { rsi_14: 'RSI(14)', atr_14: 'ATR(14)', ema_50: 'EMA(50)', ema_200: 'EMA(200)' }[key]
  if (!working || indicator.value === null) {
    return missingCalculation(name, label(row), indicator.reason ?? 'No value.')
  }
  const steps: CalculationStep[] = working.steps.map((step) => ({
    description: formatIstDate(step.day),
    expression: stepFigures(step.inputs),
    result: stepFigures(step.outputs),
  }))
  let value = formatRatio(indicator.value, 2)
  if (key === 'atr_14' && indicator.relative !== null) {
    value = `${formatInr(indicator.value)}, ${formatPercent(indicator.relative)} of the close`
    steps.push({
      description: 'As a percent of the latest close',
      expression: `${formatInr(indicator.value)} ÷ ${formatInr(prices.close)} × 100`,
      result: formatPercent(indicator.relative),
    })
  } else if (indicator.relative !== null) {
    value = `${formatInr(indicator.value)}, close ${formatPercent(indicator.relative, { signed: true })}`
    steps.push({
      description: 'The close against the average',
      expression: `(${formatInr(prices.close)} − ${formatInr(indicator.value)}) ÷ ${formatInr(indicator.value)} × 100`,
      result: formatPercent(indicator.relative, { signed: true }),
    })
  }
  const inputs = [
    closeInput(prices),
    ...Object.entries(working.parameters).map(([parameter, amount]) => ({
      name: parameter,
      value: String(amount),
      source: 'Indicator parameter',
      asOf: prices.day,
    })),
    {
      name: 'History read',
      value: `${working.sessions} sessions from ${formatIstDate(working.first_day)}`,
      source: SOURCE,
      asOf: prices.day,
    },
  ]
  if (working.seed) {
    inputs.push({
      name: 'Seed',
      value: `${working.seed.description}, ${formatIstDate(working.seed.first_day)} to ${formatIstDate(working.seed.last_day)}`,
      source: SOURCE,
      asOf: working.seed.last_day,
    })
  }
  return {
    title: working.indicator,
    result: { label: `${label(row)} on ${formatIstDate(prices.day)}`, value },
    formula: working.formula,
    inputs,
    steps,
  }
}

/** Every reason a row is missing a value, once each, so the table never shows a blank without saying why. */
function missingReasons(row: WatchlistRow): string[] {
  if (!row.prices) return row.missing ? [row.missing] : []
  const prices = row.prices
  const reasons = [
    prices.stale,
    ...CHANGES.map(({ key }) => prices[key].reason),
    prices.rsi_14.reason,
    prices.atr_14.reason,
    prices.ema_50.reason,
    prices.ema_200.reason,
    prices.range_52w.partial
      ? `The 52-week range covers ${prices.range_52w.sessions} sessions: the stored history starts ${formatIstDate(prices.first_day)}.`
      : null,
  ]
  return [...new Set(reasons.filter((reason): reason is string => reason !== null))]
}

function Figure({ open, label: name, children }: { open: () => void; label: string; children: ReactNode }) {
  return (
    <button type="button" className={styles.figure} onClick={open} aria-label={name}>
      {children}
    </button>
  )
}

function NoteCell({ row }: { row: WatchlistRow }) {
  const edit = useEditWatchlistEntry()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const inputId = useId()

  function submit(event: FormEvent) {
    event.preventDefault()
    edit.mutate({ isin: row.isin, note: draft }, { onSuccess: () => setEditing(false) })
  }

  if (!editing) {
    return (
      <div className={styles.note}>
        <span className={row.note ? undefined : styles.muted}>{row.note ?? 'No note'}</span>
        <Button
          variant="ghost"
          onClick={() => {
            setDraft(row.note ?? '')
            setEditing(true)
          }}
          aria-label={`Edit the note on ${label(row)}`}
        >
          Edit
        </Button>
      </div>
    )
  }
  return (
    <form className={styles.noteForm} onSubmit={submit}>
      <label htmlFor={inputId} className="sr-only">
        Note on {label(row)}
      </label>
      <Input
        id={inputId}
        className={styles.input}
        value={draft}
        maxLength={NOTE_LENGTH}
        onChange={(event) => setDraft(event.target.value)}
      />
      <Button type="submit" variant="primary" disabled={edit.isPending}>
        Save
      </Button>
      <Button variant="ghost" onClick={() => setEditing(false)}>
        Cancel
      </Button>
      {edit.error && (
        <p role="alert" className={styles.error}>
          {edit.error.message}
        </p>
      )}
    </form>
  )
}

function BookCell({ row }: { row: WatchlistRow }) {
  const edit = useEditWatchlistEntry()
  const selectId = useId()
  return (
    <div className={styles.stack}>
      <label htmlFor={selectId} className="sr-only">
        Book for {label(row)}
      </label>
      <NativeSelect
        id={selectId}
        className={styles.select}
        value={row.book}
        disabled={edit.isPending}
        onChange={(event) => edit.mutate({ isin: row.isin, book: event.target.value as WatchlistBook })}
      >
        {BOOK_ORDER.map((book) => (
          <option key={book} value={book}>
            {book === 'long_term' ? 'Long-term' : 'Short-term'}
          </option>
        ))}
      </NativeSelect>
      {edit.error && (
        <p role="alert" className={styles.error}>
          {edit.error.message}
        </p>
      )}
    </div>
  )
}

function RemoveCell({ row }: { row: WatchlistRow }) {
  const remove = useRemoveFromWatchlist()
  if (row.origin === 'candidate') {
    return (
      <Link to={`/candidates?isin=${row.isin}`} className={styles.link}>
        Move on the board
      </Link>
    )
  }
  return (
    <div className={styles.stack}>
      <Button variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate(row.isin)} aria-label={`Remove ${label(row)}`}>
        Remove
      </Button>
      {remove.error && (
        <p role="alert" className={styles.error}>
          {remove.error.message}
        </p>
      )}
    </div>
  )
}

function Company({ row }: { row: WatchlistRow }) {
  return (
    <div className={styles.company}>
      {row.asset_class === 'equity' ? (
        <Link to={`/dossier/${row.isin}`} className={styles.link}>
          {row.name}
        </Link>
      ) : (
        <span>{row.name}</span>
      )}
      <span className={styles.codes}>
        {row.symbol ?? row.isin}
        {row.sector_name ? ` · ${row.sector_name}` : ''}
        {row.asset_class !== 'equity' ? ` · ${ASSET_CLASS_NAMES[row.asset_class]}` : ''}
      </span>
      {row.origin === 'candidate' ? (
        <span className={styles.origin}>
          From the board{row.candidate_state ? ` (${STATE_NAMES[row.candidate_state]})` : ''} ·{' '}
          <Link to={`/candidates?isin=${row.isin}`} className={styles.link}>
            Thesis
          </Link>
        </span>
      ) : (
        <span className={styles.origin}>
          Added by hand
          {row.candidate_state && (
            <>
              {' '}
              · {STATE_NAMES[row.candidate_state]} ·{' '}
              <Link to={`/candidates?isin=${row.isin}`} className={styles.link}>
                Thesis
              </Link>
            </>
          )}
        </span>
      )}
    </div>
  )
}

function useRowPrice(row: WatchlistRow) {
  const prices = row.prices
  return useShownPrice(`isin:${row.isin}`, prices && { close: prices.close, day: prices.day })
}

function PriceCell({ row }: { row: WatchlistRow }) {
  const shown = useRowPrice(row)
  if (shown === null) return <span className={styles.muted}>No bars</span>
  const stale = shown.kind === 'close' ? row.prices?.stale != null : isStale(shown)
  return (
    <div className={styles.close}>
      <span>{formatInr(shown.price)}</span>
      <span className={styles.day}>
        {shown.kind === 'close' ? formatIstDate(shown.day) : shownLabel(shown)} {stale && <StatusBadge status="stale" />}
      </span>
    </div>
  )
}

/** The stored 1-day change, or the feed's own while the row shows a trade newer than the close. */
function OneDayCell({ row, stored }: { row: WatchlistRow; stored: ReactNode }) {
  const shown = useRowPrice(row)
  if (shown === null || shown.kind === 'close') return stored
  const change = oneDay(shown, null)
  if (change?.percent == null) {
    return (
      <span className={styles.muted} title={change?.reason ?? undefined}>
        –<span className="sr-only">{change?.reason}</span>
      </span>
    )
  }
  return <Change kind="percent" value={change.percent} />
}

function columns(show: (calculation: Calculation) => void): readonly Column<WatchlistRow>[] {
  const missing = (row: WatchlistRow, title: string, reason: string | null | undefined) => (
    <Figure open={() => show(missingCalculation(title, label(row), reason ?? 'No value.'))} label={`${title} for ${label(row)}: no value, why`}>
      <span className={styles.muted}>–</span>
    </Figure>
  )
  const storedChange = (row: WatchlistRow, key: ChangeKey, span: string) => {
    const prices = row.prices
    if (!prices) return <span className={styles.muted}>–</span>
    const change = prices[key]
    if (change.percent === null) return missing(row, `Change over ${span}`, change.reason)
    return (
      <Figure open={() => show(changeCalculation(row, prices, change, span))} label={`Change over ${span} for ${label(row)}, how was this calculated`}>
        <Change kind="percent" value={change.percent} />
      </Figure>
    )
  }
  return [
    { id: 'company', header: 'Company', sortable: true, cell: (row) => <Company row={row} /> },
    { id: 'close', header: 'Close', numeric: true, sortable: true, cell: (row) => <PriceCell row={row} /> },
    ...CHANGES.map(({ key, header, span }) => ({
      id: key,
      header,
      numeric: true,
      sortable: true,
      cell: (row: WatchlistRow) => {
        const stored = storedChange(row, key, span)
        return key === 'change_1d' ? <OneDayCell row={row} stored={stored} /> : stored
      },
    })),
    ...(['high', 'low'] as const).map((side) => ({
      id: side === 'high' ? 'from_high' : 'from_low',
      header: `From 52-week ${side}`,
      numeric: true,
      sortable: true,
      cell: (row: WatchlistRow) => {
        const prices = row.prices
        if (!prices) return <span className={styles.muted}>–</span>
        const distance = side === 'high' ? prices.range_52w.from_high : prices.range_52w.from_low
        return (
          <Figure open={() => show(rangeCalculation(row, prices, side))} label={`Distance from the 52-week ${side} for ${label(row)}, how was this calculated`}>
            {formatPercent(distance, { signed: true })}
          </Figure>
        )
      },
    })),
    ...(
      [
        { key: 'rsi_14', header: 'RSI(14)' },
        { key: 'atr_14', header: 'ATR(14) % of close' },
        { key: 'ema_50', header: 'Close vs EMA(50)' },
        { key: 'ema_200', header: 'Close vs EMA(200)' },
      ] as const
    ).map(({ key, header }) => ({
      id: key,
      header,
      numeric: true,
      sortable: true,
      cell: (row: WatchlistRow) => {
        const prices = row.prices
        if (!prices) return <span className={styles.muted}>–</span>
        const indicator = prices[key]
        if (indicator.value === null) return missing(row, header, indicator.reason)
        return (
          <Figure open={() => show(indicatorCalculation(row, prices, key))} label={`${header} for ${label(row)}, how was this calculated`}>
            {indicatorText(key, indicator)}
          </Figure>
        )
      },
    })),
    { id: 'book', header: 'Book', cell: (row) => <BookCell row={row} /> },
    { id: 'note', header: 'Note', cell: (row) => <NoteCell row={row} /> },
    { id: 'remove', header: 'Remove', cell: (row) => <RemoveCell row={row} /> },
  ]
}

function AddForm({ watched, cap }: { watched: number; cap: number }) {
  const [query, setQuery] = useState('')
  const [chosen, setChosen] = useState<Watchable | null>(null)
  const [book, setBook] = useState<WatchlistBook>('long_term')
  const [note, setNote] = useState('')
  const [added, setAdded] = useState('')
  const wanted = query.trim().toLowerCase()
  const instruments = useWatchable(wanted !== '' || chosen !== null)
  const add = useAddToWatchlist()
  const searchId = useId()
  const bookId = useId()
  const noteId = useId()

  const matches = useMemo(() => {
    if (!wanted || !instruments.data) return []
    return instruments.data.filter(
      (item) => (item.symbol ?? '').toLowerCase().includes(wanted) || item.name.toLowerCase().includes(wanted),
    )
  }, [instruments.data, wanted])

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!chosen) return
    const name = chosen.symbol ?? chosen.name
    add.mutate(
      { isin: chosen.isin, book, note },
      {
        onSuccess: () => {
          setAdded(`${name} is on the watchlist.${chosen.has_bars === false ? ` ${BARS_NEXT_RUN}` : ''}`)
          setChosen(null)
          setQuery('')
          setNote('')
        },
      },
    )
  }

  return (
    <Card
      title="Add a name"
      description={`Any share, REIT or InvIT Upstox lists, any gold or silver ETF you track in Settings, and any name with stored daily bars. A name without bars gets them on the next daily bars run. ${watched} of ${cap} watched.`}
    >
      <form className={styles.form} onSubmit={submit}>
        <div className={styles.field}>
          <label htmlFor={searchId} className={styles.label}>
            Symbol or name
          </label>
          <Input
            id={searchId}
            type="search"
            className={styles.input}
            value={query}
            autoComplete="off"
            onChange={(event) => {
              setQuery(event.target.value)
              setAdded('')
            }}
          />
        </div>
        {instruments.isError && (
          <p role="alert" className={styles.error}>
            {instruments.error.message}
          </p>
        )}
        {wanted && instruments.isLoading && <LoadingSkeleton shapes={['list']}>Finding instruments.</LoadingSkeleton>}
        {wanted && instruments.data && (
          <>
            <p className={styles.hint} role="status">
              {matches.length === 0
                ? 'No instrument matches. Track a gold or silver ETF in Settings first.'
                : `${matches.length} ${matches.length === 1 ? 'instrument matches' : 'instruments match'}${matches.length > SEARCH_LIMIT ? `, the first ${SEARCH_LIMIT} shown` : ''}.`}
            </p>
            <ul className={styles.results} aria-label="Matching instruments">
              {matches.slice(0, SEARCH_LIMIT).map((item) => (
                <li key={item.isin}>
                  <button
                    type="button"
                    className={styles.result}
                    aria-pressed={chosen?.isin === item.isin}
                    disabled={item.watched}
                    onClick={() => setChosen(item)}
                  >
                    <span>{item.name}</span>
                    <span className={styles.codes}>
                      {item.symbol ?? item.isin}
                      {item.sector_name ? ` · ${item.sector_name}` : ''}
                      {item.asset_class !== 'equity' ? ` · ${ASSET_CLASS_NAMES[item.asset_class]}` : ''}
                      {item.watched ? ' · Watched' : item.has_bars === false ? ' · No bars yet' : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
        <p className={styles.hint} aria-live="polite">
          {chosen ? `Adding ${chosen.symbol ?? chosen.name}.` : 'Pick a name from the matches.'}
        </p>
        <div className={styles.row}>
          <div className={styles.field}>
            <label htmlFor={bookId} className={styles.label}>
              Book
            </label>
            <NativeSelect id={bookId} className={styles.select} value={book} onChange={(event) => setBook(event.target.value as WatchlistBook)}>
              <option value="long_term">Long-term</option>
              <option value="short_term">Short-term</option>
            </NativeSelect>
          </div>
          <div className={`${styles.field} ${styles.grow}`}>
            <label htmlFor={noteId} className={styles.label}>
              Note <span className={styles.muted}>(optional)</span>
            </label>
            <Input
              id={noteId}
              className={styles.input}
              value={note}
              maxLength={NOTE_LENGTH}
              onChange={(event) => setNote(event.target.value)}
            />
          </div>
        </div>
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={!chosen || add.isPending}>
            {add.isPending ? 'Adding…' : 'Add to watchlist'}
          </Button>
        </div>
        {add.error && (
          <p role="alert" className={styles.error}>
            {add.error.message}
          </p>
        )}
        <p role="status" className={styles.saved}>
          {added}
        </p>
      </form>
    </Card>
  )
}

export function WatchlistScreen() {
  const watchlist = useWatchlist()
  const [sort, setSort] = useState<{ by: SortId; descending: boolean }>({ by: 'company', descending: false })
  const [calculation, setCalculation] = useState<Calculation | null>(null)
  const table = useMemo(() => columns(setCalculation), [])

  function onSort(id: string) {
    setSort((current) =>
      current.by === id ? { by: current.by, descending: !current.descending } : { by: id as SortId, descending: id !== 'company' },
    )
  }

  const data = watchlist.data
  return (
    <Page>
      <PageHeader
        title="Watchlist"
        description="The names you watch, in the long-term and short-term books, read at the end of the day from the stored daily bars. Every figure opens its working."
      />
      {watchlist.isPending && <LoadingSkeleton shapes={['table']}>Loading the watchlist.</LoadingSkeleton>}
      {watchlist.isError && (
        <p role="alert" className={styles.error}>
          {watchlist.error.message}
        </p>
      )}
      {data && (
        <>
          {BOOK_ORDER.map((book) => {
            const rows = data.books.find((group) => group.book === book)?.rows ?? []
            const notes = rows.map((row) => ({ row, reasons: missingReasons(row) })).filter((item) => item.reasons.length > 0)
            return (
              <Card key={book} title={`${BOOKS[book].title} (${rows.length})`} description={BOOKS[book].hint}>
                <DataTable
                  caption={BOOKS[book].title}
                  columns={table}
                  rows={sorted(rows, sort.by, sort.descending)}
                  rowKey={(row) => row.isin}
                  sort={{ ...sort, onSort }}
                  empty={<p className={styles.hint}>No names in this book.</p>}
                />
                {notes.length > 0 && (
                  <section className={styles.reasons} aria-label={`Missing values in the ${BOOKS[book].title.toLowerCase()}`}>
                    <h3 className={styles.subhead}>Why some values are missing</h3>
                    <ul>
                      {notes.map(({ row, reasons }) => (
                        <li key={row.isin}>
                          <strong>{label(row)}:</strong> {reasons.join(' ')}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </Card>
            )
          })}
          <AddForm watched={data.watched} cap={data.cap} />
          <Card title="Stops" description="Stops for the short-term book are not built yet.">
            <ArrivesWith arrives={STOPS} />
          </Card>
          <p className={styles.hint}>
            In market hours the Close and 1 day columns show the feed's latest trade, marked Live, or Last trade while the feed is not live. Every other reading, and the sort order, use the
            bars stored up to {formatIstDate(data.as_of)}, the whole history for every indicator.
          </p>
        </>
      )}
      {calculation && <CalculationDrawer calculation={calculation} open onClose={() => setCalculation(null)} />}
    </Page>
  )
}
