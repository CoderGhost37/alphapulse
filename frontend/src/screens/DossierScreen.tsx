import { useId, useMemo, useState, type FormEvent } from 'react'
import { Link, useParams } from 'react-router'
import { useStartResearch } from '../api/candidates'
import {
  useDossier,
  useDossierSettings,
  useSetDossierSettings,
  type Dossier,
  type DossierSettings,
  type DossierValuation,
  type FlagStatus,
  type PeerMetric,
  type RedFlag,
  type Standing,
  type ValuationMonth,
} from '../api/dossier'
import { NEWS_DAYS, useNews } from '../api/news'
import { useReports } from '../api/reports'
import { useUniverse } from '../api/universe'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { LineChart } from '../components/LineChart'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { StatusBadge, type Status } from '../components/StatusBadge'
import {
  formatExact,
  formatInr,
  formatIstDate,
  formatIstDateTime,
  formatIstMonth,
  formatPercent,
  formatPoints,
  formatRatio,
  formatZ,
} from '../lib/format'
import styles from './DossierScreen.module.css'
import { BUCKETS } from './bucketLabels'
import { STATE_NAMES } from './candidateLabels'
import { NewsList } from './NewsList'
import { FundOwnershipCard } from './FundOwnershipCard'
import { ReportsConsensus } from './ResearchReports'

const SEARCH_LIMIT = 20

export function DossierScreen() {
  const { isin } = useParams()
  return isin ? <CompanyDossier key={isin} isin={isin} /> : <Search />
}

function Search() {
  const universe = useUniverse()
  const [query, setQuery] = useState('')
  const inputId = useId()
  const wanted = query.trim().toLowerCase()
  const matches = useMemo(() => {
    if (!wanted || !universe.data) return []
    return universe.data.members.filter(
      (member) => (member.symbol ?? '').toLowerCase().includes(wanted) || member.name.toLowerCase().includes(wanted),
    )
  }, [universe.data, wanted])
  return (
    <Page>
      <PageHeader
        title="Dossier"
        description="One company on one page: how it compares with its sector, what its price assumes, its red flags and your thesis."
      />
      <Card title="Find a company" description="Search the Nifty 500 list by symbol or name.">
        <div className={styles.field}>
          <label htmlFor={inputId}>Symbol or name</label>
          <input
            id={inputId}
            type="search"
            className={styles.input}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            autoComplete="off"
          />
        </div>
        {universe.isError && (
          <p role="alert" className={styles.error}>
            The Nifty 500 list could not be loaded.
          </p>
        )}
        {wanted && universe.data && (
          <>
            <p className={styles.hint} role="status">
              {matches.length === 0
                ? 'No company in the Nifty 500 list matches.'
                : `${matches.length} ${matches.length === 1 ? 'company matches' : 'companies match'}${matches.length > SEARCH_LIMIT ? `, the first ${SEARCH_LIMIT} shown` : ''}.`}
            </p>
            <ul className={styles.results} aria-label="Matching companies">
              {matches.slice(0, SEARCH_LIMIT).map((member) => (
                <li key={member.isin}>
                  <Link to={`/dossier/${member.isin}`}>{member.name}</Link>
                  <span className={styles.codes}>{member.symbol ?? member.isin}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </Card>
    </Page>
  )
}

const TABS = [
  { id: 'research', label: 'Research', needs: null },
  {
    id: 'chart',
    label: 'Chart',
    needs: 'Daily bars are stored, but the candle chart and its indicators are not built yet (main plan item 23).',
  },
  { id: 'news', label: 'News', needs: null },
  {
    id: 'yours',
    label: 'Your side',
    needs: 'Your lots and suggestions need the holdings import and the suggestions inbox (main plan items 10, 14 and 22). The thesis is on the Research tab.',
  },
] as const

type TabId = (typeof TABS)[number]['id']

function CompanyDossier({ isin }: { isin: string }) {
  const found = useDossier(isin)
  const [tab, setTab] = useState<TabId>('research')
  const baseId = useId()
  if (found.isPending) {
    return (
      <Page>
        <PageHeader title="Dossier" />
        <p className={styles.hint}>Loading the company.</p>
      </Page>
    )
  }
  if (found.isError) {
    return (
      <Page>
        <PageHeader title="Dossier" />
        <p role="alert" className={styles.error}>
          {found.error.message}
        </p>
        <Link to="/dossier">Find another company</Link>
      </Page>
    )
  }
  const dossier = found.data
  const chosen = TABS.find((item) => item.id === tab) ?? TABS[0]
  return (
    <Page>
      <PageHeader title="Dossier" actions={<Link to="/dossier">Find another company</Link>} />
      <Header dossier={dossier} onStarted={() => void found.refetch()} />
      <div role="tablist" aria-label="Dossier tabs" className={styles.tabs}>
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={`${baseId}-${item.id}`}
            aria-selected={item.id === tab}
            aria-controls={`${baseId}-panel`}
            className={styles.tab}
            onClick={() => setTab(item.id)}
          >
            {item.label}
            {item.needs && <span className={styles.planned}> (planned)</span>}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${baseId}-panel`} aria-labelledby={`${baseId}-${chosen.id}`} className={styles.panel}>
        {chosen.id === 'research' ? (
          <Research dossier={dossier} />
        ) : chosen.id === 'news' ? (
          <DossierNews isin={dossier.isin} />
        ) : (
          <Card title={chosen.label}>
            <p className={styles.hint}>{chosen.needs}</p>
          </Card>
        )}
      </div>
    </Page>
  )
}

function DossierNews({ isin }: { isin: string }) {
  const news = useNews({ source: null, isin })
  const first = news.data?.pages[0]
  const items = news.data?.pages.flatMap((page) => page.items) ?? []
  const followed = first?.followed.some((name) => name.isin === isin) ?? false
  return (
    <Card
      title="News"
      description={`The last ${NEWS_DAYS} days from Upstox, as sent. AlphaPulse never fetches the articles.`}
      actions={<Link to={`/news?isin=${isin}`}>All news</Link>}
    >
      {news.isPending && <p className={styles.hint}>Loading the news.</p>}
      {news.isError && (
        <p role="alert" className={styles.error}>
          {news.error.message}
        </p>
      )}
      {first && !followed && (
        <p className={styles.hint}>
          Upstox is asked only about names held, on the watchlist or in research, candidate or watchlist state. Start
          research or watch this company to collect its news.
        </p>
      )}
      {first &&
        (items.length === 0 ? (
          <p className={styles.hint}>No news stored for this company in the last {NEWS_DAYS} days.</p>
        ) : (
          <NewsList items={items} sources={first.sources} hideNames />
        ))}
      {news.hasNextPage && (
        <Button variant="secondary" onClick={() => void news.fetchNextPage()} disabled={news.isFetchingNextPage}>
          Show older items
        </Button>
      )}
    </Card>
  )
}

function Header({ dossier, onStarted }: { dossier: Dossier; onStarted: () => void }) {
  const start = useStartResearch()
  return (
    <section className={styles.header} aria-label="Company">
      <h2 className={styles.company}>{dossier.name}</h2>
      <dl className={styles.facts}>
        <div>
          <dt>Symbol</dt>
          <dd className={styles.mono}>{dossier.symbol ?? 'No symbol'}</dd>
        </div>
        <div>
          <dt>ISIN</dt>
          <dd className={styles.mono}>{dossier.isin}</dd>
        </div>
        <div>
          <dt>Sector</dt>
          <dd>{dossier.sector_name}</dd>
        </div>
        <div>
          <dt>Market cap (AMFI)</dt>
          <dd>
            {BUCKETS[dossier.bucket]}
            {dossier.amfi_rank !== null && `, rank ${dossier.amfi_rank}`}
          </dd>
        </div>
        <div>
          <dt>Latest close</dt>
          <dd>
            {dossier.close ? (
              <>
                <span className="tabular">{formatInr(dossier.close.close)}</span> on {formatIstDate(dossier.close.day)}
              </>
            ) : (
              'No daily bar stored'
            )}
          </dd>
        </div>
        <div>
          <dt>Research</dt>
          <dd>
            {dossier.state ? (
              <Link to={`/candidates?isin=${dossier.isin}`}>{STATE_NAMES[dossier.state]} on the board</Link>
            ) : (
              <Button
                variant="primary"
                disabled={start.isPending}
                onClick={() => start.mutate({ isin: dossier.isin }, { onSuccess: onStarted })}
              >
                {start.isPending ? 'Starting…' : 'Start research'}
              </Button>
            )}
          </dd>
        </div>
      </dl>
      {start.error && (
        <p role="alert" className={styles.error}>
          {start.error.message}
        </p>
      )}
    </section>
  )
}

function Research({ dossier }: { dossier: Dossier }) {
  return (
    <div className={styles.research}>
      <Peers dossier={dossier} />
      <Valuation dossier={dossier} />
      <ReportsCard dossier={dossier} />
      <FundOwnershipCard isin={dossier.isin} symbol={dossier.symbol} />
      <RedFlags flags={dossier.red_flags} />
      <ThesisCard dossier={dossier} />
    </div>
  )
}

function metricValue(metric: PeerMetric, value: string | null): string {
  switch (metric.unit) {
    case 'percent':
      return formatPercent(value)
    case 'percentage_points':
      return formatPoints(value)
    case 'ratio':
      return formatRatio(value, 2)
    case null:
      return '–'
    default: {
      const unknown: never = metric.unit
      return unknown
    }
  }
}

function Peers({ dossier }: { dossier: Dossier }) {
  const { peers } = dossier
  const tierA = peers.metrics.filter((metric) => metric.tier === 'A')
  const tierB = peers.metrics.filter((metric) => metric.tier === 'B')
  const columns: readonly Column<PeerMetric>[] = [
    {
      id: 'metric',
      header: 'Metric',
      cell: (metric) => (
        <span className={styles.stack}>
          {metric.label}
          {metric.stand_in && <StatusBadge status="estimated" label="Stand-in" />}
        </span>
      ),
    },
    {
      id: 'value',
      header: 'Value',
      numeric: true,
      cell: (metric) =>
        metric.value === null ? (
          <span title={metric.reason ?? undefined}>
            –<span className="sr-only">{metric.reason ? `, ${metric.reason}` : ''}</span>
          </span>
        ) : (
          <span className={styles.stack}>
            {metricValue(metric, metric.value)}
            {metric.note && <span className={styles.codes}>Adjusted</span>}
          </span>
        ),
    },
    { id: 'median', header: 'Sector median', numeric: true, cell: (metric) => metricValue(metric, metric.median) },
    {
      id: 'rank',
      header: 'Rank',
      numeric: true,
      cell: (metric) => (metric.rank === null ? '–' : `${metric.rank} of ${metric.with_value}`),
    },
    { id: 'z', header: 'Z', numeric: true, cell: (metric) => formatZ(metric.z) },
    { id: 'weight', header: 'Weight', numeric: true, cell: (metric) => formatExact(metric.weight) },
  ]
  const missing = tierA.filter((metric) => metric.value === null && metric.reason)
  const adjusted = tierA.filter((metric) => metric.note)
  return (
    <Card
      title="Peer view"
      description={`Against the ${peers.members} Nifty 500 members of ${dossier.sector_name}, on the sector's own metric set (${peers.set_file}), from the statements known at ${formatIstDateTime(peers.as_of)}. Rank 1 is the best in the metric's direction; Z is signed so that higher is better.`}
    >
      <p className={styles.summary}>
        {!peers.member
          ? `${dossier.symbol ?? dossier.name} is not a Nifty 500 member now, so it has no company score.`
          : peers.composite === null
            ? 'No company score: it has no Z on any weighed metric.'
            : `Company score ${formatZ(peers.composite)}, ranked ${peers.rank} of ${peers.ranked} in ${dossier.sector_name}${peers.partial ? ' (partial: it lacks a Z that others have)' : ''}.`}
      </p>
      <DataTable caption={`Peer view of ${dossier.name}`} columns={columns} rows={tierA} rowKey={(metric) => metric.id} />
      {missing.length > 0 && (
        <ul className={styles.notes} aria-label="Why a value is missing">
          {missing.map((metric) => (
            <li key={metric.id}>
              {metric.label}: {metric.reason}.
            </li>
          ))}
        </ul>
      )}
      {adjusted.length > 0 && (
        <ul className={styles.notes} aria-label="Adjusted values">
          {adjusted.map((metric) => (
            <li key={metric.id}>
              {metric.label}: {metric.note}.
            </li>
          ))}
        </ul>
      )}
      {tierB.length > 0 && (
        <p className={styles.hint}>
          Not available yet, since they need document extraction: {tierB.map((metric) => metric.label).join(', ')}.
        </p>
      )}
    </Card>
  )
}

function standingText(name: string, now: string, standing: Standing, show: (value: string) => string): string {
  return `${name} ${show(now)} against its own median of ${show(standing.median)} over ${standing.months} month ends: at or above ${formatPercent(standing.percentile, { decimals: 0 })} of them.`
}

function peText(value: string | null): string {
  return value === null ? 'not meaningful' : `${formatRatio(value, 2)}×`
}

type Series = 'pe' | 'earnings_yield'

function Valuation({ dossier }: { dossier: Dossier }) {
  const worth = dossier.valuation
  return (
    <Card
      title="Valuation"
      description="P/E and earnings yield against the company's own history: each month end's close over the newest yearly basic EPS known by then (a year counts from two months after it ends), with EPS on today's share basis across stored bonuses and splits."
    >
      {worth.missing ? (
        <p className={styles.hint}>No valuation: {worth.missing}.</p>
      ) : (
        <>
          <dl className={styles.figures}>
            <div>
              <dt>P/E</dt>
              <dd className="tabular">{peText(worth.pe)}</dd>
            </div>
            <div>
              <dt>Earnings yield</dt>
              <dd className="tabular">{formatPercent(worth.earnings_yield)}</dd>
            </div>
            <div>
              <dt>Basic EPS ({worth.eps ? formatIstMonth(worth.eps.year) : '–'})</dt>
              <dd className="tabular">{formatInr(worth.eps?.rupees)}</dd>
            </div>
            <div>
              <dt>Price</dt>
              <dd className="tabular">{formatInr(dossier.close?.close)}</dd>
            </div>
          </dl>
          <History worth={worth} />
        </>
      )}
      <ReverseDcf dossier={dossier} />
    </Card>
  )
}

function History({ worth }: { worth: DossierValuation }) {
  const everyPe = worth.history.every((month) => month.pe !== null)
  const [series, setSeries] = useState<Series>(everyPe ? 'pe' : 'earnings_yield')
  if (worth.history.length === 0) {
    return <p className={styles.hint}>No history: {worth.history_missing}.</p>
  }
  const shown = series === 'pe' && everyPe ? 'pe' : 'earnings_yield'
  const points = worth.history.map((month) => ({
    label: formatIstMonth(month.month_end),
    value: (shown === 'pe' ? month.pe : month.earnings_yield) ?? '0',
  }))
  const first = worth.history[0]!
  const last = worth.history[worth.history.length - 1]!
  const columns: readonly Column<ValuationMonth>[] = [
    { id: 'month', header: 'Month end', cell: (month) => formatIstDate(month.month_end) },
    { id: 'close', header: 'Close', numeric: true, cell: (month) => formatInr(month.close) },
    {
      id: 'eps',
      header: 'Basic EPS',
      numeric: true,
      cell: (month) => `${formatInr(month.eps.rupees)} (${formatIstMonth(month.eps.year)})`,
    },
    { id: 'pe', header: 'P/E', numeric: true, cell: (month) => peText(month.pe) },
    { id: 'ey', header: 'Earnings yield', numeric: true, cell: (month) => formatPercent(month.earnings_yield) },
  ]
  return (
    <section className={styles.section} aria-label="Own history">
      <h3 className={styles.subhead}>Against its own history</h3>
      <ul className={styles.notes}>
        {worth.pe_standing && worth.pe && <li>{standingText('P/E', worth.pe, worth.pe_standing, peText)}</li>}
        {worth.earnings_yield_standing && worth.earnings_yield && (
          <li>
            {standingText('Earnings yield', worth.earnings_yield, worth.earnings_yield_standing, (value) =>
              formatPercent(value),
            )}
          </li>
        )}
        {worth.note && <li>EPS {worth.note.charAt(0).toLowerCase() + worth.note.slice(1)}.</li>}
      </ul>
      <div className={styles.toggle} role="group" aria-label="Series to draw">
        <button
          type="button"
          className={styles.choice}
          aria-pressed={shown === 'pe'}
          disabled={!everyPe}
          onClick={() => setSeries('pe')}
        >
          P/E
        </button>
        <button
          type="button"
          className={styles.choice}
          aria-pressed={shown === 'earnings_yield'}
          onClick={() => setSeries('earnings_yield')}
        >
          Earnings yield
        </button>
      </div>
      {!everyPe && <p className={styles.hint}>P/E is not drawn: EPS was not positive at some month ends.</p>}
      <LineChart
        summary={`${shown === 'pe' ? 'P/E' : 'Earnings yield'} of the company at ${worth.history.length} month ends from ${formatIstDate(first.month_end)} to ${formatIstDate(last.month_end)}. Every value is in the table below.`}
        points={points}
        unit={shown === 'pe' ? 'P/E (×)' : 'Earnings yield (%)'}
      />
      <details className={styles.details}>
        <summary>Every month end ({worth.history.length})</summary>
        <DataTable
          caption="P/E and earnings yield by month end"
          columns={columns}
          rows={[...worth.history].reverse()}
          rowKey={(month) => month.month_end}
        />
      </details>
    </section>
  )
}

function ReverseDcf({ dossier }: { dossier: Dossier }) {
  const dcf = dossier.valuation.reverse_dcf
  return (
    <section className={styles.section} aria-label="Reverse DCF">
      <h3 className={styles.subhead}>Reverse DCF</h3>
      <div className={styles.beside}>
        {dcf.growth === null ? (
          <p className={styles.hint}>No reverse DCF: {dcf.missing}.</p>
        ) : (
          <p className={styles.headline}>
            The price assumes <span className="tabular">{formatPercent(dcf.growth)}</span>{' '}
            EPS growth a year for {dcf.years} years.
          </p>
        )}
        <TargetUpside isin={dossier.isin} />
      </div>
      <p className={styles.hint}>
        Price {formatInr(dossier.close?.close)}, basic EPS {formatInr(dossier.valuation.eps?.rupees)}, discounted at{' '}
        {formatPercent(dcf.discount_rate)} a year, with {formatPercent(dcf.terminal_growth)} terminal growth after year{' '}
        {dcf.years}. EPS stands in for the cash a share earns, and the growth is the lowest, to 0.01 percentage points,
        at which EPS growing for {dcf.years} years and then at the terminal rate is worth the price.
      </p>
      <DcfSettingsForm />
    </section>
  )
}

/** The median target's upside, beside what the price assumes, once a current report is entered. */
function TargetUpside({ isin }: { isin: string }) {
  const reports = useReports(isin)
  const summary = reports.data?.summary
  if (!summary || summary.current === 0) return null
  const counted = `${summary.current} current ${summary.current === 1 ? 'report' : 'reports'}`
  if (summary.median_target === null) {
    return (
      <p className={styles.hint}>
        The {counted} {summary.current === 1 ? 'has' : 'have'} no target, so there is no upside to compare.
      </p>
    )
  }
  return (
    <p className={styles.headline}>
      The median target, <span className="tabular">{formatInr(summary.median_target)}</span> from {summary.with_target}{' '}
      of {counted},{' '}
      {summary.upside === null ? (
        'has no upside without a stored close.'
      ) : (
        <>
          is <Change kind="percent" value={summary.upside} /> from the latest close.
        </>
      )}
    </p>
  )
}

function DcfSettingsForm() {
  const settings = useDossierSettings()
  if (!settings.data) return null
  return <DcfSettingsFields key={`${settings.data.discount_rate}-${settings.data.terminal_growth}`} saved={settings.data} />
}

function DcfSettingsFields({ saved }: { saved: DossierSettings }) {
  const save = useSetDossierSettings()
  const [rate, setRate] = useState(saved.discount_rate)
  const [terminal, setTerminal] = useState(saved.terminal_growth)
  const rateId = useId()
  const terminalId = useId()

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate({ discount_rate: rate, terminal_growth: terminal })
  }

  return (
    <form className={styles.form} onSubmit={submit} aria-label="Reverse DCF settings">
      <div className={styles.field}>
        <label htmlFor={rateId}>Discount rate, % a year (1 to 30)</label>
        <input id={rateId} className={styles.input} inputMode="decimal" value={rate} onChange={(e) => setRate(e.target.value)} />
      </div>
      <div className={styles.field}>
        <label htmlFor={terminalId}>Terminal growth, % a year (0 to 10, below the discount rate)</label>
        <input
          id={terminalId}
          className={styles.input}
          inputMode="decimal"
          value={terminal}
          onChange={(e) => setTerminal(e.target.value)}
        />
      </div>
      <div className={styles.actions}>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? 'Saving…' : 'Save rates'}
        </Button>
      </div>
      <p className={styles.hint}>The rates apply to every company's reverse DCF.</p>
      {save.error && (
        <p role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
    </form>
  )
}

function ReportsCard({ dossier }: { dossier: Dossier }) {
  const reports = useReports(dossier.isin)
  return (
    <Card
      title="Research reports"
      description={
        dossier.state
          ? 'Read only here. Reports are added, edited and deleted on the candidate sheet.'
          : 'Reports are added from the candidate sheet after Start research.'
      }
      actions={dossier.state ? <Link to={`/candidates?isin=${dossier.isin}`}>Add or edit on the candidate sheet</Link> : undefined}
    >
      {reports.isPending && <p className={styles.hint}>Loading the reports.</p>}
      {reports.isError && (
        <p role="alert" className={styles.error}>
          {reports.error.message}
        </p>
      )}
      {reports.data && <ReportsConsensus consensus={reports.data} />}
    </Card>
  )
}

const FLAG_BADGES: Record<FlagStatus, { status: Status; label: string }> = {
  raised: { status: 'warning', label: 'Raised' },
  clear: { status: 'ok', label: 'Clear' },
  no_data: { status: 'stale', label: 'No data' },
  not_applicable: { status: 'estimated', label: 'Does not apply' },
  not_built: { status: 'estimated', label: 'Not built' },
}

function RedFlags({ flags }: { flags: readonly RedFlag[] }) {
  const raised = flags.filter((flag) => flag.status === 'raised').length
  return (
    <Card
      title="Red flags"
      description="Each rule in words with the numbers that decided it. A flag marked Stand-in reads what Upstox sends in place of the usual measure."
    >
      <p className={styles.summary}>
        {raised === 0 ? 'No flag is raised.' : `${raised} ${raised === 1 ? 'flag is' : 'flags are'} raised.`}
      </p>
      <ul className={styles.flags}>
        {flags.map((flag) => (
          <li key={flag.id} className={styles.flag}>
            <span className={styles.flagHead}>
              <span className={styles.flagName}>{flag.label}</span>
              <StatusBadge {...FLAG_BADGES[flag.status]} />
              {flag.stand_in && <StatusBadge status="estimated" label="Stand-in" />}
            </span>
            {flag.status !== 'not_built' && <span className={styles.hint}>Rule: {flag.rule}</span>}
            {flag.stand_in && <span className={styles.hint}>Stands in for {flag.stand_in}.</span>}
            <span className={styles.detail}>{flag.detail}</span>
          </li>
        ))}
      </ul>
    </Card>
  )
}

const THESIS_FIELDS = [
  ['why_company', 'Why this company'],
  ['why_now', 'Why now'],
  ['must_go_right', 'What must go right'],
  ['proves_wrong', 'What would prove the thesis wrong'],
  ['exit_triggers', 'Exit triggers'],
] as const

function ThesisCard({ dossier }: { dossier: Dossier }) {
  const { thesis } = dossier
  const edit = `/candidates?isin=${dossier.isin}`
  return (
    <Card
      title="Thesis"
      actions={dossier.state ? <Link to={edit}>Edit on the candidate board</Link> : undefined}
      description={
        dossier.thesis_updated_at ? `Last changed ${formatIstDateTime(dossier.thesis_updated_at)}. Read only here.` : undefined
      }
    >
      {thesis ? (
        <dl className={styles.thesis}>
          {THESIS_FIELDS.map(([key, label]) => (
            <div key={key}>
              <dt>{label}</dt>
              <dd>{thesis[key] ?? 'Not written'}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className={styles.hint}>
          {dossier.state ? 'No thesis written yet.' : 'Start research to write a thesis on the candidate board.'}
        </p>
      )}
    </Card>
  )
}
