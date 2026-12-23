import { ChevronDown, Waves } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { usePicksToday, type PickAction, type PicksToday } from '../api/picks'
import { TREND20, useTrendCalm, useTrendCalmAdvice, type TrendCalm, type TrendCalmAdvice, type TrendCalmBuy, type TrendCalmLeft, type TrendCalmPool } from '../api/trendcalm'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatRupees } from '../lib/format'
import { holdsNow, onFundList, todaySays, todayStance, type TodayStance } from './pickSentences'
import today from './TrendTodayBase.module.css'
import { Reason } from './TrendCalmReason'
import { adviceState, savedBudget, useNewDayReadsAgain, useToday, waitsPart, waitsWhole } from './trendCalmShared'
import {
  ABOVE_SLOT,
  BUDGET_SHARED,
  FUND_LIST_FAILED,
  NOT_SIZED,
  AGREE_ON_RULE,
  REREAD_NEEDED,
  BOOK_UNKNOWN,
  NO_FUND_LIST,
  NO_PRICE,
  PREVIEW_ONLY,
  QUIET_NONE,
  SELL_ALL,
  SHORT_TERM,
  TODAY_DESCRIPTION,
  TODAY_STEPS,
  TODAY_TITLE,
  TODAY_WORDS,
  TRACKING_NOTE,
  WAIT_TAG,
  bothLine,
  boughtHereNotThere,
  heldTodayBuys,
  heldTodaySells,
  heldTodaySilent,
  listedHereNotThere,
  buyLead,
  buyNote,
  fallNote,
  growwSyncLine,
  leavingOn,
  leftWhen,
  leftWhy,
  nextReviewLine,
  outsideRule,
  ownLines,
  quietHeld,
  reviewTitle,
  sizedUntilLine,
  slotLine,
  soldTodayBuys,
  soldTodayKeeps,
  soldTodaySilent,
  soldTodayTrims,
  partTodaySells,
  leavingTodayTrims,
  waitsTodaySells,
  waitsTodayBuys,
  waitsTodaySilent,
  leavingTodayKeeps,
  stalePrice,
  totalLine,
  youHold,
} from './trendCalmSentences'
import styles from './TrendTodayScreen.module.css'

/**
 * Today as it would be if it acted on Trend 20, beside the Today that acts on Fund picks. It
 * reads what the Trend 20 page reads and stores nothing, so it can be set aside or become Today.
 */
export function TrendTodayScreen() {
  const reading = useTrendCalm(TREND20)
  const page = reading.data?.kind === 'page' ? reading.data.page : null
  useNewDayReadsAgain()
  return (
    <Page>
      <PageHeader title={TODAY_TITLE} description={TODAY_DESCRIPTION} />
      {reading.isPending && <LoadingSkeleton shapes={['summary', 'checklist']}>Loading the rule.</LoadingSkeleton>}
      {reading.isError && <LoadFailed message={reading.error.message} onRetry={() => void reading.refetch()} retrying={reading.isFetching} />}
      {reading.data?.kind === 'missing' && (
        <EmptyState icon={Waves} title="No run of the rule yet">
          <p>The rule is worked out once the day's closes are stored. What it asks of you appears here after the first run.</p>
        </EmptyState>
      )}
      {page && <Body page={page} />}
    </Page>
  )
}

function Body({ page }: { page: TrendCalm }) {
  // Read once a visit: the Trend 20 page saves the amount, and this page only shows it.
  const [budget] = useState(savedBudget)
  const advice = useTrendCalmAdvice(budget, TREND20)
  const picks = usePicksToday()
  const day = useToday()
  return (
    <>
      <p className={today.notice}>{PREVIEW_ONLY}</p>
      {advice.isPending && <LoadingSkeleton shapes={['checklist']}>Working out what to do.</LoadingSkeleton>}
      {advice.isError && <LoadFailed message={advice.error.message} onRetry={() => void advice.refetch()} retrying={advice.isFetching} />}
      {advice.data && (
        <Checklist
          page={page}
          advice={advice.data}
          refreshFailed={advice.isError}
          day={day}
          // A Today that could not be read again is not set beside a fresh Trend 20.
          picks={!picks.isError && picks.data?.status === 'ready' ? picks.data : null}
          picksState={picks.isError ? 'failed' : picks.isPending ? 'loading' : 'read'}
          retryPicks={() => void picks.refetch()}
          retryingPicks={picks.isFetching}
        />
      )}
      <Footer page={page} />
    </>
  )
}

interface ChecklistProps {
  page: TrendCalm
  advice: TrendCalmAdvice
  refreshFailed: boolean
  day: string
  picks: PicksToday | null
  picksState: 'loading' | 'failed' | 'read'
  retryPicks: () => void
  retryingPicks: boolean
}

function Checklist({ page, advice, refreshFailed, day, picks, picksState, retryPicks, retryingPicks }: ChecklistProps) {
  const { sizing, stale, lead } = adviceState(advice, refreshFailed, day)
  const said = new Map<string, PickAction>(picks?.actions.map((action) => [action.isin, action]) ?? [])
  // Only a fund list read says what Today does with a stock; without one the rows say nothing of it.
  const todayOf = (isin: string) => (picks === null ? undefined : todaySays(said.get(isin) ?? null))
  const sales = advice.left.filter((line) => line.quantity !== null && !line.pending)
  const sized = advice.buys.filter((buy) => buy.sizing === 'shares')
  const quiet = advice.left.filter((line) => line.quantity === null || line.pending)
  const known = advice.groww_waiting === null && !stale
  const steps: { key: string; title: string; lead: string; rows: ReactNode[]; after?: ReactNode }[] = []
  if (sales.length > 0)
    steps.push({
      key: 'sell',
      ...TODAY_STEPS.sell,
      rows: sales.map((line) => <SellRow key={line.isin} line={stale ? { ...line, own: null } : line} pool={advice.pool} today={todayOf(line.isin)} />),
    })
  if (advice.buys.length > 0)
    steps.push({
      key: sizing ? 'buy' : 'later',
      ...(sizing ? TODAY_STEPS.buy : TODAY_STEPS.later),
      rows: advice.buys.map((buy) => <BuyRow key={buy.isin} buy={buy} pool={advice.pool} sizing={sizing} today={todayOf(buy.isin)} />),
      after: sizing && sized.length > 0 ? <p className={today.quietLine}>{totalLine(advice.buy_amount, advice.buy_charges)}</p> : undefined,
    })

  return (
    <>
      <div className={today.cards}>
        <Card title="Your money for this rule">
          <p className={today.matchLine}>
            <strong className={today.matchFigure}>{formatRupees(advice.budget)}</strong> <span>{slotLine(advice.slot)}</span>
          </p>
          <p className={today.small}>
            {BUDGET_SHARED} <Link to="/trend-20">Open Trend 20</Link>
          </p>
          <p className={today.small}>{fallNote(page.record.worst_fall.rule)}</p>
        </Card>
        <Card title="Against Today" className={today.match}>
          <Against advice={advice} sizing={sizing} stale={stale} picks={picks} state={picksState} onRetry={retryPicks} retrying={retryingPicks} />
        </Card>
      </div>
      <section className={today.planHead} aria-label="The review">
        <h2 className={today.planTitle}>{reviewTitle(advice.review_date, sizing)}</h2>
        <ul className={today.facts}>
          {sizing && advice.sizes_until !== null && <li>{sizedUntilLine(advice.sizes_until)}</li>}
          <li>{nextReviewLine(advice.next_review)}</li>
          <li>{growwSyncLine(advice.holdings_as_of)}</li>
        </ul>
        <p className={sizing ? today.cardText : today.banner}>{lead}</p>
      </section>
      {steps.map((step, index) => (
        <Step key={step.key} number={index + 1} title={step.title} lead={step.lead} after={step.after}>
          {step.rows}
        </Step>
      ))}
      {(advice.held.length > 0 || quiet.length > 0) && (
        <NothingToDo count={advice.held.length + quiet.length}>
          {advice.held.map((held) => (
            <Quiet key={held.isin} tag="Hold" name={held.name} note={quietHeld(held.quantity)} today={todayOf(held.isin)} />
          ))}
          {quiet.map((line) => (
            <Quiet
              key={line.isin}
              tag={line.pending ? 'Leaves' : 'Left'}
              name={line.name}
              note={line.pending ? `${leavingOn(line)}${line.quantity !== null ? ` ${youHold(line.quantity)}` : ''}` : known ? QUIET_NONE : leftWhen(line)}
              today={todayOf(line.isin)}
            />
          ))}
        </NothingToDo>
      )}
    </>
  )
}

/** Where Today, acting on Fund picks, and Trend 20 part ways over his stocks. */
interface AgainstProps {
  advice: TrendCalmAdvice
  sizing: boolean
  stale: boolean
  picks: PicksToday | null
  state: 'loading' | 'failed' | 'read'
  onRetry: () => void
  retrying: boolean
}

function Against({ advice, sizing, stale, picks, state, onRetry, retrying }: AgainstProps) {
  if (picks === null) {
    if (state === 'loading') return <LoadingSkeleton shapes={['text']}>Reading Today.</LoadingSkeleton>
    if (state === 'failed')
      return (
        <div className={styles.against}>
          <p className={today.cardText}>{FUND_LIST_FAILED}</p>
          <Button variant="secondary" onClick={onRetry} disabled={retrying}>
            {retrying ? 'Trying again' : 'Try again'}
          </Button>
        </div>
      )
    return <p className={today.cardText}>{NO_FUND_LIST}</p>
  }
  const said = new Map<string, PickAction>(picks.actions.map((action) => [action.isin, action]))
  const of = (isin: string) => said.get(isin) ?? null
  const stance = (isin: string) => todayStance(of(isin))
  const names = (stocks: readonly { name: string }[]) => stocks.map((stock) => stock.name)
  const members = [...advice.buys, ...advice.held]
  const both = members.filter((m) => onFundList(of(m.isin)?.action ?? null)).length
  // What he holds is compared only while Groww's sync is his whole book and the advice is current.
  const book = advice.groww_waiting === null && advice.holdings_as_of !== null && !stale
  const held = advice.left.filter((line) => line.quantity !== null && !line.pending)
  // His own lots split a stock that left three ways: sell every share, sell some and keep the
  // rest until long-term, or keep every share until long-term.
  const leaving = held.filter((line) => !waitsWhole(line) && !waitsPart(line))
  const part = held.filter(waitsPart)
  const waiting = held.filter(waitsWhole)
  const soon = advice.left.filter((line) => line.quantity !== null && line.pending)
  const rule = new Set([...members.map((m) => m.isin), ...advice.left.map((line) => line.isin)])
  const where = <T extends { isin: string }>(stocks: readonly T[], ...ways: TodayStance[]) => stocks.filter((stock) => ways.includes(stance(stock.isin)))
  const differences = (
    [
      [heldTodaySells, where(advice.held, 'sells', 'trims')],
      [heldTodayBuys, where(advice.held, 'buys')],
      [heldTodaySilent, where(advice.held, 'none')],
      [soldTodayKeeps, where([...leaving, ...part], 'holds')],
      [soldTodayTrims, where(leaving, 'trims')],
      [soldTodayBuys, where([...leaving, ...part], 'buys')],
      [soldTodaySilent, where([...leaving, ...part], 'none')],
      [partTodaySells, where(part, 'sells', 'trims')],
      [leavingTodayKeeps, where(soon, 'holds', 'buys', 'none')],
      [leavingTodayTrims, where(soon, 'trims')],
      [waitsTodaySells, where(waiting, 'sells', 'trims')],
      [waitsTodayBuys, where(waiting, 'buys')],
      [waitsTodaySilent, where(waiting, 'none')],
    ] as const
  )
    .filter(([, stocks]) => stocks.length > 0)
    .map(([line, stocks]) => line(names(stocks)))
  const outside = picks.actions.filter((action) => holdsNow(action) && !rule.has(action.isin))
  const bought = sizing ? advice.buys.filter((buy) => buy.sizing === 'shares' && stance(buy.isin) !== 'buys') : []
  const listedOnly = sizing ? [] : members.filter((m) => !onFundList(of(m.isin)?.action ?? null))
  const lines = [
    ...(book ? differences : [stale ? REREAD_NEEDED : BOOK_UNKNOWN]),
    book && differences.length === 0 && advice.held.length + held.length + soon.length > 0 ? AGREE_ON_RULE : null,
    bought.length > 0 ? boughtHereNotThere(names(bought)) : null,
    listedOnly.length > 0 ? listedHereNotThere(names(listedOnly)) : null,
    book && outside.length > 0 ? outsideRule(names(outside)) : null,
  ].filter((line) => line !== null)
  return (
    <div className={styles.against}>
      <p className={today.matchLine}>
        <strong className={today.matchFigure}>
          {both} of {members.length}
        </strong>{' '}
        <span>{bothLine(both, members.length)}</span>
      </p>
      {lines.length > 0 && (
        <ul className={styles.lines}>
          {lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

function Step({ number, title, lead, after, children }: { number: number; title: string; lead: string; after?: ReactNode; children: ReactNode }) {
  const headingId = useId()
  return (
    <section className={today.step} aria-labelledby={headingId}>
      <header className={today.stepHead}>
        <span className={today.stepNumber} aria-hidden>
          {number}
        </span>
        <div>
          <h2 id={headingId}>
            <span className="sr-only">Step {number}.</span> {title}
          </h2>
          <p>{lead}</p>
        </div>
      </header>
      <ul className={today.rows}>{children}</ul>
      {after}
    </section>
  )
}

function Row({ tag, name, symbol, size, children }: { tag: string; name: string; symbol: string | null; size: ReactNode; children: ReactNode }) {
  return (
    <li className={styles.row}>
      <span className={today.head}>
        <span className={today.name}>
          <strong>{name}</strong>
          {symbol && <span className={today.muted}>{symbol}</span>}
          <span className={today.tag}>{tag}</span>
        </span>
        {size && <span className={today.size}>{size}</span>}
      </span>
      {children}
    </li>
  )
}

function TodayLine({ text }: { text: string | undefined }) {
  return text === undefined ? null : <span className={styles.today}>{text}</span>
}

function SellRow({ line, pool, today: said }: { line: TrendCalmLeft; pool: TrendCalmPool; today: string | undefined }) {
  const lines = line.own !== null ? ownLines(line.own) : [SELL_ALL, SHORT_TERM]
  // His own lots can say to keep every share until it is long-term: then nothing is sold now.
  return (
    <Row tag={waitsWhole(line) ? WAIT_TAG : 'Sell'} name={line.name} symbol={line.symbol} size={<strong>{youHold(line.quantity ?? '0')}</strong>}>
      <span className={today.reason}>
        {leftWhen(line)} {leftWhy(line, pool)}
      </span>
      <ul className={styles.lines}>
        {lines.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ul>
      <TodayLine text={said} />
    </Row>
  )
}

function BuyRow({ buy, pool, sizing, today: said }: { buy: TrendCalmBuy; pool: TrendCalmPool; sizing: boolean; today: string | undefined }) {
  let size: ReactNode
  if (!sizing) size = <span>{NOT_SIZED}</span>
  else
    switch (buy.sizing) {
      case 'shares':
        size = (
          <>
            <strong>{buyLead(buy.shares ?? 0)}</strong> <span>{buyNote(buy.amount, buy.price?.close ?? null, buy.price?.close_date ?? null)}</span>
          </>
        )
        break
      case 'above_slot':
        size = <strong>{ABOVE_SLOT}</strong>
        break
      case 'no_price':
        size = <strong>{NO_PRICE}</strong>
        break
      case 'stale_price':
        size = <strong>{stalePrice(buy.price?.close_date ?? null)}</strong>
        break
      case 'not_sized':
        size = <span>{NOT_SIZED}</span>
    }
  return (
    <Row tag="Buy" name={buy.name} symbol={buy.symbol} size={size}>
      <span className={today.reason}>
        <Reason reason={buy.reason} pool={pool} />
      </span>
      <TodayLine text={said} />
    </Row>
  )
}

function NothingToDo({ count, children }: { count: number; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  return (
    <section className={today.noChange}>
      <button type="button" className={today.noChangeToggle} aria-expanded={open} aria-controls={listId} onClick={() => setOpen(!open)}>
        <span>
          <strong>Nothing to do</strong>{' '}
          <span className={today.muted}>
            · {count} {count === 1 ? 'stock' : 'stocks'}
          </span>
        </span>
        <ChevronDown size={18} aria-hidden className={today.moreIcon} />
      </button>
      {open && (
        <ul id={listId} className={today.noChangeList}>
          {children}
        </ul>
      )}
    </section>
  )
}

function Quiet({ tag, name, note, today: said }: { tag: string; name: string; note: string; today: string | undefined }) {
  return (
    <li className={styles.quiet}>
      <span className={today.tag}>{tag}</span>
      <strong>{name}</strong>
      <span className={today.muted}>{note}</span>
      <TodayLine text={said} />
    </li>
  )
}

function Footer({ page }: { page: TrendCalm }) {
  return (
    <footer className={today.footer}>
      <section aria-labelledby="trend-today-method">
        <h2 id="trend-today-method">How the rule works</h2>
        {page.rule_text.map((line) => (
          <p key={line}>{line}</p>
        ))}
        <p>{TRACKING_NOTE}</p>
      </section>
      <section aria-labelledby="trend-today-words">
        <h2 id="trend-today-words">Words on this screen</h2>
        <dl className={today.words}>
          {TODAY_WORDS.map((entry) => (
            <div key={entry.word}>
              <dt>{entry.word}</dt>
              <dd>{entry.meaning}</dd>
            </div>
          ))}
        </dl>
      </section>
    </footer>
  )
}
