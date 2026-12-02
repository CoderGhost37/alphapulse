import Big from 'big.js'
import { Globe } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import {
  formatPeriod,
  rawContentUrl,
  SOURCE_LABELS,
  useMacroSeries,
  useObservations,
  type MacroSeries,
  type Observation,
  type SeriesEdition,
} from '../api/macro'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LineChart } from '../components/LineChart'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { PortfolioOnly } from '../shell/PortfolioGate'
import { formatIstDate, formatIstDateTime } from '../lib/format'
import styles from './MarketScreen.module.css'
import { FlowsCard, MarketStripCard } from './MarketStripCard'
import { NiftyValuationCard } from './NiftyValuation'

type SourceFilter = 'all' | MacroSeries['source']

/** Two decimals for scanning. The detail table shows the value exactly as stored. */
function shortValue(value: string): string {
  return new Big(value).toFixed(2)
}

function matches(series: MacroSeries, words: string[]): boolean {
  const text = `${series.name} ${series.code} ${series.geography}`.toLowerCase()
  return words.every((word) => text.includes(word))
}

export function MarketScreen() {
  const series = useMacroSeries()
  const [source, setSource] = useState<SourceFilter>('all')
  const [search, setSearch] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const sourceId = useId()

  const sources = useMemo(
    () => [...new Set((series.data ?? []).map((item) => item.source))],
    [series.data],
  )
  const rows = useMemo(() => {
    const words = search.toLowerCase().split(/\s+/).filter(Boolean)
    return (series.data ?? []).filter(
      (item) => (source === 'all' || item.source === source) && matches(item, words),
    )
  }, [series.data, source, search])
  const selected = series.data?.find((item) => item.id === selectedId) ?? null

  const columns: readonly Column<MacroSeries>[] = [
    { id: 'name', header: 'Series', cell: (item) => item.name },
    { id: 'area', header: 'Area', cell: (item) => item.geography },
    { id: 'source', header: 'Source', cell: (item) => SOURCE_LABELS[item.source] },
    {
      id: 'period',
      header: 'Latest period',
      cell: (item) => (item.latest ? <span className={styles.period}>{formatPeriod(item.latest.period_start, item)}</span> : '—'),
    },
    {
      id: 'value',
      header: 'Value',
      numeric: true,
      cell: (item) => (item.latest ? shortValue(item.latest.value) : '—'),
    },
    { id: 'unit', header: 'Unit', cell: (item) => item.unit },
    {
      id: 'stored',
      header: 'Stored',
      cell: (item) => (item.latest ? formatIstDate(item.latest.known_from) : '—'),
    },
    {
      id: 'open',
      header: 'Detail',
      cell: (item) => (
        <Button
          variant="secondary"
          aria-label={`Show ${item.name}, ${item.geography}`}
          aria-pressed={item.id === selectedId}
          onClick={() => setSelectedId(item.id)}
        >
          Show
        </Button>
      ),
    },
  ]

  return (
    <Page>
      <PageHeader
        title="Market"
        description="Where the market stands at the last close, and the official macro series the research funnel reads. Every value names its source and its as-of, and each revision is kept."
      />
      <MarketStripCard />
      <NiftyValuationCard />
      <Card title="Macro series" description="World Bank and IMF yearly series, the World Bank Pink Sheet's monthly commodity prices, MOSPI's monthly industrial production and CPI and its quarterly real GVA by sector, the Office of the Economic Adviser's monthly WPI served by MOSPI, and FRED's monthly US rates, dollar, Brent and rupee.">
        {series.isPending && <LoadingSkeleton shapes={['list']}>Loading the macro series.</LoadingSkeleton>}
        {series.isError && <p role="alert">{series.error.message}</p>}
        {series.data && series.data.length === 0 && (
          <EmptyState icon={Globe} title="No macro series yet">
            <p>The macro jobs have not stored anything. Run them from the System tab under Settings.</p>
          </EmptyState>
        )}
        {series.data && series.data.length > 0 && (
          <>
            <div className={styles.filters}>
              <div className={styles.field}>
                <label htmlFor={sourceId}>Source</label>
                <NativeSelect id={sourceId} value={source} onChange={(event) => setSource(event.target.value as SourceFilter)}>
                  <option value="all">All sources</option>
                  {sources.map((item) => (
                    <option key={item} value={item}>
                      {SOURCE_LABELS[item]}
                    </option>
                  ))}
                </NativeSelect>
              </div>
              <label className={styles.field}>
                <span>Search</span>
                <Input
                  type="search"
                  value={search}
                  placeholder="Name, code or area"
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
              <p className={styles.count} aria-live="polite">
                {rows.length} of {series.data.length} series
              </p>
            </div>
            <DataTable
              caption="Macro series list"
              columns={columns}
              rows={rows}
              rowKey={(item) => String(item.id)}
              empty={<p>No series match.</p>}
            />
          </>
        )}
      </Card>
      {selected && <SeriesDetail series={selected} />}
      <FlowsCard />
    </Page>
  )
}

function SeriesDetail({ series }: { series: MacroSeries }) {
  const [asOfDay, setAsOfDay] = useState('')
  const observations = useObservations(series.id, asOfDay || null)
  const chronological = useMemo(() => observations.data?.points ?? [], [observations.data])
  const points = useMemo(() => [...chronological].reverse(), [chronological])
  const chartPoints = useMemo(
    () =>
      chronological.map((point) => ({
        label: formatPeriod(point.period_start, series),
        value: point.value,
      })),
    [chronological, series],
  )

  const columns: readonly Column<Observation>[] = [
    { id: 'period', header: 'Period', cell: (point) => <span className={styles.period}>{formatPeriod(point.period_start, series)}</span> },
    { id: 'value', header: 'Value', numeric: true, cell: (point) => point.value },
    { id: 'revisions', header: 'Revisions', numeric: true, cell: (point) => point.revisions },
    { id: 'stored', header: 'Stored', cell: (point) => formatIstDateTime(point.known_from) },
    {
      id: 'raw',
      header: 'Raw response',
      cell: (point) => (
        <a href={rawContentUrl(point.artifact_id)} target="_blank" rel="noreferrer">
          #{point.artifact_id}
        </a>
      ),
    },
  ]

  return (
    <Card
      title={`${series.name}, ${series.geography}`}
      description={`${SOURCE_LABELS[series.source]} · ${series.code} · ${series.unit}`}
      actions={
        <label className={styles.field}>
          <span>As known on</span>
          <Input type="date" value={asOfDay} onChange={(event) => setAsOfDay(event.target.value)} />
        </label>
      }
    >
      {observations.isPending && <LoadingSkeleton shapes={['chart']}>Loading observations.</LoadingSkeleton>}
      {observations.isError && <p role="alert">{observations.error.message}</p>}
      {observations.data && (
        <>
          <p className={styles.asOf}>
            Values as AlphaPulse knew them at {formatIstDateTime(observations.data.as_of)}. Newest period first.
          </p>
          {observations.data.edition && <EditionNote edition={observations.data.edition} />}
          {chartPoints.length > 1 && (
            <LineChart
              summary={`${series.name}, ${series.geography}, ${chartPoints[0]!.label} to ${chartPoints[chartPoints.length - 1]!.label}, ${series.unit}`}
              points={chartPoints}
              unit={series.unit}
            />
          )}
          <DataTable
            caption={`Observations of ${series.name}, ${series.geography}`}
            columns={columns}
            rows={points}
            rowKey={(point) => point.period_start}
            empty={<p>Nothing was stored for this series by then.</p>}
          />
        </>
      )}
    </Card>
  )
}

/** What the source file AlphaPulse had at `as_of` says about the series, and when each date was. */
function EditionNote({ edition }: { edition: SeriesEdition }) {
  return (
    <dl className={styles.edition}>
      <div>
        <dt>Publisher updated</dt>
        <dd>{formatIstDate(edition.published_on)}</dd>
      </div>
      <div>
        <dt>Captured</dt>
        <dd>{formatIstDateTime(edition.known_from)}</dd>
      </div>
      <div>
        <dt>Source file</dt>
        <dd>
          <PortfolioOnly fallback={`#${edition.artifact.id}`}>
            <a href={rawContentUrl(edition.artifact.id)} target="_blank" rel="noreferrer">
              #{edition.artifact.id}
            </a>
          </PortfolioOnly>
        </dd>
      </div>
      <div className={styles.wide}>
        <dt>Definition</dt>
        <dd>{edition.definition}</dd>
      </div>
      <div className={styles.wide}>
        <dt>Credit</dt>
        <dd className={styles.credit}>{edition.attribution}</dd>
      </div>
    </dl>
  )
}
