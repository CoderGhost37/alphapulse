import Big from 'big.js'
import { ArrowRight, Briefcase, Eye, Funnel, Inbox, Newspaper } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { useCandidateBoard } from '../api/candidates'
import { useHoldings, type Holding, type Holdings } from '../api/holdings'
import { NEWS_DAYS, useHeadlines } from '../api/news'
import { useResearchRun, useResearchRuns, type SectorScore } from '../api/sectors'
import { useSuggestions } from '../api/suggestions'
import { useWatchlist, type WatchlistRow } from '../api/watchlist'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatInr, formatIstDate, formatIstDateTime, formatQuantity, formatZ } from '../lib/format'
import { STATE_NAMES } from './candidateLabels'
import { NewsList } from './NewsList'
import { STAGES } from './stageLabels'
import { AttentionCard } from './TodayAttention'
import { isHeld } from './todayHoldings'
import styles from './TodayScreen.module.css'
import { TodayStrip } from './TodayStrip'

const MOVERS = 5
const TOP_SECTORS = 5
const HEADLINES = 10
const TOP_SUGGESTIONS = 3

function Figure({ label, value, children, featured = false }: { label: string; value: ReactNode; children: ReactNode; featured?: boolean }) {
  return (
    <div className={featured ? styles.featuredFigure : styles.figure}>
      <dt className={styles.figureLabel}>{label}</dt>
      <dd className={styles.figureValue}>{value}</dd>
      <dd className={styles.figureNote}>{children}</dd>
    </div>
  )
}

function span(days: readonly string[]): string {
  const sorted = [...new Set(days)].sort()
  if (sorted.length === 0) return ''
  const first = formatIstDate(sorted[0])
  const last = formatIstDate(sorted[sorted.length - 1])
  return first === last ? first : `${first} to ${last}`
}

function dayChangeNote(held: readonly Holding[]): string {
  const counted = held.filter((row) => row.day_change !== null)
  const latest = span(counted.map((row) => row.price?.day ?? ''))
  const previous = span(counted.map((row) => row.day_change?.previous_day ?? ''))
  return `Latest close or NAV of ${latest} against the one before (${previous})`
}

function BookFigures({ book }: { book: Holdings }) {
  const rows = book.accounts.flatMap((group) => group.holdings)
  const held = rows.filter(isHeld)
  const totals = book.totals
  const priced = held.filter((row) => row.price !== null)
  const prices = span(priced.map((row) => row.price?.day ?? ''))
  const left = totals.day_change_left_out
  return (
    <dl className={styles.figures}>
      <Figure featured label="Value" value={totals.value === null ? 'No value' : <span className="tabular">{formatInr(totals.value)}</span>}>
        {priced.length === 0
          ? `None of the ${held.length} holdings has a price yet.`
          : `${priced.length} of ${held.length} holdings priced, at prices of ${prices}.`}
        {totals.unpriced > 0 && ` ${totals.unpriced} without a price ${totals.unpriced === 1 ? 'is' : 'are'} left out.`}
      </Figure>
      <Figure
        label="Day change"
        value={
          totals.day_change === null ? (
            '–'
          ) : (
            <>
              <Change kind="inr" value={totals.day_change} />
              {totals.day_change_percent !== null && (
                <span className={styles.figureSecond}>
                  <Change kind="percent" value={totals.day_change_percent} />
                </span>
              )}
            </>
          )
        }
      >
        {totals.day_change === null
          ? 'No holding has a fresh price with one stored before it.'
          : `${dayChangeNote(held)}, for ${totals.day_change_counted} of ${held.length} holdings.`}
        {totals.day_change !== null && left > 0 && ` ${left} without a fresh price or an earlier one ${left === 1 ? 'is' : 'are'} left out.`}
      </Figure>
      <Figure
        label="Unrealised gain"
        value={
          totals.gain === null ? (
            '–'
          ) : (
            <>
              <Change kind="inr" value={totals.gain} />
              {totals.gain_percent !== null && (
                <span className={styles.figureSecond}>
                  <Change kind="percent" value={totals.gain_percent} />
                </span>
              )}
            </>
          )
        }
      >
        {totals.gain === null
          ? 'No holding is priced.'
          : `Value less the ${formatInr(totals.priced_invested)} invested in the priced holdings, at prices of ${prices}.`}
      </Figure>
      <Figure
        label="XIRR, a year"
        value={totals.xirr.percent === null ? '–' : <Change kind="percent" value={totals.xirr.percent} />}
      >
        {totals.xirr.percent === null
          ? totals.xirr.reason
          : `Every buy, sell and payout, closed by the value on ${formatIstDate(book.as_of)}.`}
      </Figure>
    </dl>
  )
}

function BookCard() {
  const holdings = useHoldings()
  const held = holdings.data?.accounts.flatMap((group) => group.holdings).filter(isHeld) ?? []
  const unlotted = holdings.data?.totals.without_lots ?? 0
  return (
    <Card
      title="Portfolio"
      description={
        holdings.data
          ? `Latest stored Upstox close or AMFI NAV through ${formatIstDate(holdings.data.as_of)}.`
          : 'Valued at the latest stored Upstox close or AMFI NAV.'
      }
      actions={
        <Link className={styles.link} to="/holdings">
          Holdings
        </Link>
      }
    >
      {holdings.isPending && <p role="status">Loading the book.</p>}
      {holdings.isError && <p role="alert">{holdings.error.message}</p>}
      {holdings.data && held.length === 0 && unlotted === 0 && (
        <EmptyState icon={Briefcase} title="Nothing held" compact>
          <p>
            No holdings yet: enter them on{' '}
            <Link className={styles.link} to="/import">
              Import
            </Link>
            .
          </p>
        </EmptyState>
      )}
      {holdings.data && held.length > 0 && <BookFigures book={holdings.data} />}
      {holdings.data && unlotted > 0 && (
        <p className={styles.muted}>
          Groww lists {unlotted} {unlotted === 1 ? 'holding' : 'holdings'} with no lots yet, worth{' '}
          <span className="tabular">{formatInr(holdings.data.totals.without_lots_value)}</span> at the latest stored closes. They are left out of the
          book&apos;s figures until the Groww trade export is imported.
        </p>
      )}
    </Card>
  )
}

function SuggestionsCard() {
  const suggestions = useSuggestions({ state: 'open', limit: TOP_SUGGESTIONS })
  const open = suggestions.data?.counts.open ?? 0
  return (
    <Card
      title="Suggestions"
      description={`What your rules and the data health checks ask you to consider, the newest ${TOP_SUGGESTIONS} open first.`}
      actions={
        <Link className={styles.link} to="/suggestions">
          Inbox
        </Link>
      }
    >
      {suggestions.isPending && <p role="status">Loading the suggestions.</p>}
      {suggestions.isError && <p role="alert">{suggestions.error.message}</p>}
      {suggestions.data && open === 0 && (
        <EmptyState icon={Inbox} title="Nothing open" compact>
          <p>A suggestion arrives when one of your rules fires, a job fails or the Upstox token nears its expiry.</p>
        </EmptyState>
      )}
      {suggestions.data && open > 0 && (
        <>
          <p className={styles.funnelLine}>
            <strong className="tabular">{formatQuantity(String(open))}</strong> open
          </p>
          <ol className={styles.suggestionList} aria-label="Newest open suggestions">
            {suggestions.data.suggestions.map((suggestion) => (
              <li key={suggestion.id} className={styles.suggestion}>
                <strong>{suggestion.headline}</strong>
                <span className={styles.muted}>{suggestion.action}</span>
              </li>
            ))}
          </ol>
        </>
      )}
    </Card>
  )
}

function oneDay(row: WatchlistRow): Big | null {
  const percent = row.prices?.change_1d.percent
  return percent == null ? null : new Big(percent)
}

function MoverList({ title, rows }: { title: string; rows: readonly WatchlistRow[] }) {
  return (
    <section className={styles.movers} aria-label={title}>
      <h3 className={styles.subhead}>{title}</h3>
      {rows.length === 0 ? (
        <p className={styles.muted}>None.</p>
      ) : (
        <ol className={styles.moverList}>
          {rows.map((row) => (
            <li key={row.isin} className={styles.mover}>
              <span className={styles.moverName}>
                <strong>{row.symbol ?? row.name}</strong>
                <span className={styles.muted}>
                  {' '}
                  {formatInr(row.prices?.close)}, close of {formatIstDate(row.prices?.day)}
                </span>
              </span>
              <Change kind="percent" value={row.prices?.change_1d.percent ?? '0'} />
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

function MoversCard() {
  const watchlist = useWatchlist()
  const rows = watchlist.data?.books.flatMap((book) => book.rows) ?? []
  const moved = rows.filter((row) => oneDay(row) !== null)
  const byMove = [...moved].sort((a, b) => (oneDay(b) as Big).cmp(oneDay(a) as Big))
  const up = byMove.filter((row) => (oneDay(row) as Big).gt(0)).slice(0, MOVERS)
  const down = byMove
    .filter((row) => (oneDay(row) as Big).lt(0))
    .reverse()
    .slice(0, MOVERS)
  return (
    <Card
      title="Watchlist movers"
      description={`The largest 1-day moves on the watchlist, up to ${MOVERS} each way, from stored Upstox daily closes.`}
      actions={
        <Link className={styles.link} to="/watchlist">
          Watchlist
        </Link>
      }
    >
      {watchlist.isPending && <p role="status">Loading the watchlist.</p>}
      {watchlist.isError && <p role="alert">{watchlist.error.message}</p>}
      {watchlist.data && rows.length === 0 && (
        <EmptyState icon={Eye} title="Nothing is on the watchlist" compact>
          <p>
            Add names on the{' '}
            <Link className={styles.link} to="/watchlist">
              Watchlist
            </Link>
            .
          </p>
        </EmptyState>
      )}
      {watchlist.data && rows.length > 0 && moved.length === 0 && (
        <p className={styles.muted}>
          None of the {formatQuantity(String(rows.length))} watched names has a 1-day change yet: each needs two stored closes.
        </p>
      )}
      {moved.length > 0 && (
        <div className={styles.moverColumns}>
          <MoverList title="Up" rows={up} />
          <MoverList title="Down" rows={down} />
        </div>
      )}
    </Card>
  )
}

function bySector(a: SectorScore, b: SectorScore): number {
  return new Big(b.composite ?? '0').cmp(new Big(a.composite ?? '0'))
}

function ResearchLead() {
  const runs = useResearchRuns()
  const latest = runs.data?.[0] ?? null
  const run = useResearchRun(latest?.id ?? null, null)
  const board = useCandidateBoard()
  const top = run.data?.sectors.filter((sector) => sector.composite !== null).sort(bySector).slice(0, TOP_SECTORS) ?? []
  const boardRows = board.data?.groups.flatMap((group) => group.rows) ?? []
  const shortlisted = boardRows.filter((row) => row.on_shortlist).length
  return (
    <Card className={styles.research} title="Latest research run">
      {latest && <p className={styles.runDate}>{formatIstDateTime(latest.taken_at)}</p>}
      {runs.isPending && <p role="status">Loading the research runs.</p>}
      {runs.isError && <p role="alert">{runs.error.message}</p>}
      {runs.data && latest === null && (
        <EmptyState icon={Funnel} title="No research run yet" compact>
          <p>
            Take one on{' '}
            <Link className={styles.link} to="/sectors">
              Sectors
            </Link>
            .
          </p>
        </EmptyState>
      )}
      <div className={styles.researchGrid}>
        <section className={styles.shortlist} aria-label="Shortlist and candidates">
          <h3 className={styles.leadHeading}>Sector shortlist</h3>
          {board.isPending && <p role="status">Loading the candidate board.</p>}
          {board.isError && <p role="alert">{board.error.message}</p>}
          {board.data && (
            <>
              <p className={styles.funnelLine}>
                {board.data.run === null ? (
                  'No shortlist without a research run.'
                ) : (
                  <>
                    <strong className="tabular">{formatQuantity(String(shortlisted))}</strong>{' '}
                    {shortlisted === 1 ? 'name is' : 'names are'} on the shortlist of the run of{' '}
                    {formatIstDate(board.data.run.taken_at)}.{' '}
                    <Link className={styles.link} to="/screen">
                      Screen
                    </Link>
                  </>
                )}
              </p>
              <dl className={styles.counts}>
                {board.data.groups.map((group) => (
                  <div key={group.state}>
                    <dt>{STATE_NAMES[group.state]}</dt>
                    <dd className="tabular">{formatQuantity(String(group.rows.length))}</dd>
                  </div>
                ))}
              </dl>
              <nav className={styles.researchLinks} aria-label="Research details">
                <Link className={styles.link} to="/candidates">Candidates <ArrowRight size={14} aria-hidden /></Link>
                <Link className={styles.link} to="/sources">Sources</Link>
              </nav>
            </>
          )}
        </section>
        {latest && (
          <section className={styles.sectorPanel} aria-label="Top sectors">
            <h3 className={styles.sectionHeading}>Top sectors</h3>
            {run.isPending && <p role="status">Loading the run.</p>}
            {run.isError && <p role="alert">{run.error.message}</p>}
            {run.data && top.length === 0 && <p className={styles.muted}>No sector has a composite in this run.</p>}
            {top.length > 0 && (
              <ol className={styles.sectorList}>
                {top.map((sector) => (
                  <li key={sector.sector_code} className={styles.sector}>
                    <span className={styles.sectorName}>{sector.sector_name}</span>
                    <span className={`${styles.sectorScore} tabular`}>{formatZ(sector.composite)}</span>
                    <span className={styles.sectorStage} title={sector.stage.detail ?? undefined}>
                      {sector.stage.value ? STAGES[sector.stage.value].name : 'No stage'}
                    </span>
                  </li>
                ))}
              </ol>
            )}
            <Link className={styles.link} to="/sectors">
              All sectors
            </Link>
          </section>
        )}
      </div>
    </Card>
  )
}

function HeadlinesCard() {
  const news = useHeadlines(HEADLINES)
  return (
    <Card
      title="Headlines"
      description={`The newest Upstox news of the last ${NEWS_DAYS} days on names held, watched or in research, up to ${HEADLINES}.`}
      actions={
        <Link className={styles.link} to="/news">
          All news
        </Link>
      }
    >
      {news.isPending && <p role="status">Loading the headlines.</p>}
      {news.isError && <p role="alert">{news.error.message}</p>}
      {news.data && news.data.items.length === 0 && (
        <EmptyState icon={Newspaper} title={`No headlines in the last ${NEWS_DAYS} days`} compact>
          {news.data.followed.length === 0
            ? 'No name is held, watched or in research, so Upstox is asked for nothing.'
            : 'Upstox has sent nothing on the followed names in that time. It sends each name’s latest few items.'}
        </EmptyState>
      )}
      {news.data && news.data.items.length > 0 && (
        <NewsList items={news.data.items} sources={news.data.sources} hideSummaries />
      )}
    </Card>
  )
}

export function TodayScreen() {
  return (
    <Page>
      <PageHeader
        title="Today"
        actions={
          <Button variant="primary" asChild>
            <Link to="/holdings">View holdings <ArrowRight size={15} aria-hidden /></Link>
          </Button>
        }
      />
      <ResearchLead />
      <BookCard />
      <TodayStrip />
      <div className={styles.grid}>
        <AttentionCard />
        <SuggestionsCard />
      </div>
      <MoversCard />
      <HeadlinesCard />
    </Page>
  )
}
