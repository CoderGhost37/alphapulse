import { ChevronDown, ChevronRight, Layers } from 'lucide-react'
import { useId, useState, type MouseEvent } from 'react'
import { PlanChangedError, usePendingTicks, usePicksToday, useSetPlaced, type PickAction, type PicksMonth, type PicksPlan, type PicksPortfolio, type PicksToday } from '../api/picks'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { Modal } from '../components/Modal'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatPercent } from '../lib/format'
import { PickDetail } from './PickDetail'
import { RebuildPlanDialog } from './RebuildPlan'
import {
  ACTION_TAG,
  BUILD_BUTTON,
  CHARGES_NOTE,
  EARLIER_SALES_TAX,
  KEPT_OUTSIDE,
  PREVIEW_NOTE,
  REBUILD_BUTTON,
  STEPS,
  STOCKS_ONLY_NOTE,
  SUGGESTION_NOTE,
  TICK_SAVING,
  WORDS,
  builtWithLine,
  cashAfterLine,
  cashLine,
  cashNote,
  cashSentence,
  chargesLine,
  costLines,
  countsCash,
  coverageLine,
  gainLine,
  growwNote,
  growwSyncedLine,
  holdingsAgeLine,
  isQuiet,
  lateSplitNote,
  listSize,
  matchSentence,
  nextListLine,
  planChangedNotes,
  planTitle,
  pricesLine,
  progressLine,
  quietNote,
  rowReason,
  rowTaxNote,
  sizeLine,
  staleHoldingsNote,
  stalePlanNote,
  taxLines,
  trackingSentence,
  tradesThroughLine,
  waitingNote,
  type QuietAction,
} from './pickSentences'
import styles from './TodayScreen.module.css'

export function TodayScreen() {
  const today = usePicksToday()
  const data = today.data
  const ready = data?.status === 'ready' && data.month && data.portfolio ? { ...data, month: data.month, portfolio: data.portfolio } : null
  return (
    <Page>
      <PageHeader
        title="Today"
        description={ready ? [coverageLine(ready.month), pricesLine(ready.actions, ready.plan !== null)].filter(Boolean).join(' ') : undefined}
      />
      {today.isPending && <LoadingSkeleton shapes={['summary', 'checklist', 'checklist']}>Loading today’s plan.</LoadingSkeleton>}
      {today.isError && <LoadFailed message={today.error.message} onRetry={() => void today.refetch()} retrying={today.isFetching} />}
      {data && !ready && (
        <EmptyState icon={Layers} title="No fund list yet">
          <p>The first month of fund holdings has not been loaded yet. Suggestions appear here once it is.</p>
        </EmptyState>
      )}
      {ready && <Checklist today={ready} />}
    </Page>
  )
}

interface Ready extends PicksToday {
  month: PicksMonth
  portfolio: PicksPortfolio
}

/** What a row needs from the screen. */
interface RowContext {
  month: PicksMonth
  portfolio: PicksPortfolio
  size: number
  // The plan counts money he stated was waiting in Groww.
  withCash: boolean
  selected: string | null
  errors: Readonly<Record<string, string>>
  // Rows whose own tick is still being saved, with the value being saved.
  pending: ReadonlyMap<string, boolean>
  open: (isin: string) => void
  tick: (action: PickAction, placed: boolean) => void
}

function Checklist({ today }: { today: Ready }) {
  const [selected, setSelected] = useState<string | null>(null)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [planNotice, setPlanNotice] = useState<string | null>(null)
  const [rebuilding, setRebuilding] = useState(false)
  const pending = usePendingTicks()
  const setPlaced = useSetPlaced()
  const { plan, portfolio, month, actions } = today
  const action = actions.find((candidate) => candidate.isin === selected) ?? null
  const quiet = actions.filter(isQuiet)
  const stale = plan ? stalePlanNote(today.as_of, plan.groww_synced_at) : staleHoldingsNote(today.as_of, portfolio.holdings_as_of)
  const size = listSize(today.counts)
  const withCash = countsCash(plan)

  function tick(target: PickAction, placed: boolean) {
    if (!plan) return
    setErrors((current) => Object.fromEntries(Object.entries(current).filter(([isin]) => isin !== target.isin)))
    setPlanNotice(null)
    setPlaced.mutate(
      { planId: plan.id, isin: target.isin, placed },
      {
        onError: (error) => {
          if (error instanceof PlanChangedError) setPlanNotice(error.message)
          else setErrors((current) => ({ ...current, [target.isin]: error.message }))
        },
      },
    )
  }

  const context: RowContext = { month, portfolio, size, withCash, selected, errors, pending, open: setSelected, tick }

  return (
    <>
      {portfolio.holdings_as_of === null && (
        <p className={styles.notice}>Your Groww holdings are not synced yet, so buys show no share counts.</p>
      )}
      {stale && <p className={styles.notice}>{stale}</p>}
      <div className={styles.cards}>
        <Card title="Since you started">
          <p className={styles.cardText}>{trackingSentence(today.tracking.started_on)}</p>
        </Card>
        <Card title="How close you are" className={styles.match}>
          <p className={styles.matchLine}>
            {today.match.pct !== null && <strong className={styles.matchFigure}>{formatPercent(today.match.pct, { decimals: 0 })}</strong>}{' '}
            <span>{matchSentence(today.match.pct, actions, plan !== null, portfolio.holdings_as_of !== null, withCash)}</span>
          </p>
          <p className={styles.small}>{KEPT_OUTSIDE}</p>
        </Card>
      </div>
      <PlanHead today={today} notice={planNotice} saving={pending.size > 0} onRebuild={() => setRebuilding(true)} />
      {plan && <CostCard plan={plan} sales={actions.filter((pick) => pick.action === 'sell' || pick.action === 'trim')} />}
      {STEPS.map((step) => ({ step, members: actions.filter((pick) => (step.kinds as readonly string[]).includes(pick.action)) }))
        .filter(({ members }) => members.length > 0)
        .map(({ step, members }, index) => (
          <StepSection key={step.id} number={index + 1} title={step.title} lead={step.lead} members={members} context={context} />
        ))}
      {quiet.length > 0 && <NothingToDo actions={quiet} context={context} />}
      {portfolio.unpriced.length > 0 && (
        <p className={styles.quietLine}>No price is on file yet for {listed(portfolio.unpriced)}, so your stock value leaves them out.</p>
      )}
      {portfolio.left_alone.length > 0 && (
        <p className={styles.quietLine}>Gold and silver ETFs stay as they are: {listed(portfolio.left_alone)}.</p>
      )}
      <Footer method={today.method} />
      <Modal open={action !== null} onClose={() => setSelected(null)} title="Recommendation details" wide>
        {action && <PickDetail action={action} month={month} size={size} withCash={withCash} />}
      </Modal>
      <RebuildPlanDialog
        plan={plan}
        portfolio={portfolio}
        actions={actions}
        open={rebuilding}
        onClose={() => {
          setRebuilding(false)
          setPlanNotice(null)
        }}
      />
    </>
  )
}

function listed(names: readonly string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

function PlanHead({ today, notice, saving, onRebuild }: { today: Ready; notice: string | null; saving: boolean; onRebuild: () => void }) {
  const { plan } = today
  const headingId = useId()
  const progressId = useId()
  const waiting = plan === null ? waitingNote(today.plan_waiting, today.waiting_for) : null
  const cash = plan === null ? cashSentence(today.actions) : null
  const builtWith = plan === null ? null : builtWithLine(plan)
  // A plan's warnings, each of which the rebuild clears, go in one banner with the button.
  const warnings =
    plan === null
      ? []
      : [lateSplitNote(plan), ...planChangedNotes(plan, today.month), plan.cash_stated ? null : STOCKS_ONLY_NOTE].filter((note) => note !== null)
  // A rebuild sent while a tick is saving could reach the api first and size from shares that
  // already count that trade.
  const button = (
    <>
      <Button className={styles.rebuild} onClick={onRebuild} disabled={saving}>
        {plan === null ? BUILD_BUTTON : REBUILD_BUTTON}
      </Button>
      {saving && <p className={styles.small}>{TICK_SAVING}</p>}
    </>
  )
  return (
    <section className={styles.planHead} aria-labelledby={headingId}>
      <h2 id={headingId} className={styles.planTitle}>
        {planTitle(plan?.month ?? today.month.month, plan !== null)}
      </h2>
      <ul className={styles.facts}>
        <li>{holdingsAgeLine(plan?.month ?? today.month.month, today.as_of)}</li>
        {plan && <li>{nextListLine(plan)}</li>}
        <li>{growwSyncedLine(plan ? plan.groww_synced_at : today.portfolio.holdings_as_of)}</li>
        {builtWith && <li>{builtWith}</li>}
      </ul>
      {plan && (
        <div className={styles.progress}>
          <span id={progressId}>{progressLine(plan)}</span>
          <progress value={plan.steps_done} max={Math.max(plan.steps_total, 1)} aria-labelledby={progressId} />
          <span className={styles.small}>Tick each step after you place it in Groww.</span>
        </div>
      )}
      {notice && (
        <p role="alert" className={styles.banner}>
          {notice}
        </p>
      )}
      {plan !== null &&
        (warnings.length > 0 ? (
          <div className={styles.banner}>
            {warnings.map((note) => (
              <p key={note}>{note}</p>
            ))}
            {button}
          </div>
        ) : (
          button
        ))}
      {plan === null && (
        <div className={styles.banner}>
          <p>{PREVIEW_NOTE}</p>
          {waiting && <p>{waiting}</p>}
          {cash && <p>{cash}</p>}
          {button}
        </div>
      )}
    </section>
  )
}

function CostCard({ plan, sales }: { plan: PicksPlan; sales: readonly PickAction[] }) {
  const cash = cashLine(plan)
  const why = cashNote(plan)
  const [taxLead, ...taxRest] = taxLines(plan, sales)
  return (
    <Card title="What the plan costs">
      <dl className={styles.costs}>
        {costLines(plan).map((line) => (
          <div key={line.label}>
            <dt>{line.label}</dt>
            <dd>{line.value}</dd>
          </div>
        ))}
        <div className={styles.cash}>
          <dt>{cash.label}</dt>
          <dd>{cash.value}</dd>
        </div>
      </dl>
      {why && <p className={styles.small}>{why}</p>}
      <section className={styles.tax} aria-label="Tax">
        <p className={styles.taxLead}>{taxLead}</p>
        {plan.earlier_sales_done && <p>{EARLIER_SALES_TAX}</p>}
        {taxRest.map((line) => (
          <p key={line}>{line}</p>
        ))}
        {plan.tax_note && <p>{plan.tax_note}</p>}
        <p>{tradesThroughLine(plan)}</p>
      </section>
      <p className={styles.small}>{CHARGES_NOTE}</p>
    </Card>
  )
}

function StepSection({ number, title, lead, members, context }: { number: number; title: string; lead: string; members: PickAction[]; context: RowContext }) {
  const headingId = useId()
  return (
    <section className={styles.step} aria-labelledby={headingId}>
      <header className={styles.stepHead}>
        <span className={styles.stepNumber} aria-hidden>
          {number}
        </span>
        <div>
          <h2 id={headingId}>
            <span className="sr-only">Step {number}.</span> {title}
          </h2>
          <p>{lead}</p>
        </div>
      </header>
      <ul className={styles.rows}>
        {members.map((pick) => (
          <StepRow key={pick.isin} action={pick} context={context} />
        ))}
      </ul>
    </section>
  )
}

function StepRow({ action, context }: { action: PickAction; context: RowContext }) {
  const size = sizeLine(action, context.portfolio)
  const step = action.step
  const note = growwNote(step)
  const error = context.errors[action.isin]
  const errorId = useId()

  function openUnlessTick(event: MouseEvent<HTMLLIElement>) {
    if (event.target instanceof Element && event.target.closest('[data-tick]')) return
    context.open(action.isin)
  }

  return (
    <li className={styles.row} data-selected={action.isin === context.selected} onClick={openUnlessTick}>
      <button type="button" className={styles.open} aria-haspopup="dialog">
        <span className={styles.head}>
          <span className={styles.name}>
            <strong>{action.name}</strong>
            <span className={styles.tag}>{ACTION_TAG[action.action]}</span>
          </span>
          <span className={styles.size}>
            <strong>{size.lead}</strong> <span>{size.note}</span>
          </span>
        </span>
        <span className={styles.reason}>{rowReason(action, context.month, context.size, context.withCash)}</span>
        {step && <StepMeta action={action} />}
        {note && <span className={styles.groww}>{note}</span>}
      </button>
      {step?.can_tick ? (
        <label className={styles.tick} data-tick>
          <input
            type="checkbox"
            checked={context.pending.get(action.isin) ?? step.placed_at !== null}
            disabled={context.pending.has(action.isin)}
            onChange={(event) => context.tick(action, event.target.checked)}
            aria-describedby={error ? errorId : undefined}
          />
          <span>Placed</span> <span className="sr-only">{action.name} in Groww</span>
        </label>
      ) : (
        <ChevronRight size={16} aria-hidden className={styles.chevron} />
      )}
      {error && (
        <p id={errorId} role="alert" className={styles.rowError}>
          {error}
        </p>
      )}
    </li>
  )
}

/** The money line under a step: a sale's gain and charges, or a buy's charges and the cash left. */
function StepMeta({ action }: { action: PickAction }) {
  const step = action.step
  if (!step) return null
  const charges = chargesLine(step)
  const sale = action.action === 'sell' || action.action === 'trim'
  const gain = sale ? gainLine(step) : null
  const taxNote = gain === null ? null : rowTaxNote(step, gain)
  const after = sale ? null : cashAfterLine(step)
  return (
    <span className={styles.meta}>
      {gain?.kind === 'text' && <span>{gain.text}</span>}
      {gain?.kind === 'parts' &&
        gain.parts.map((part) => (
          <span key={part.label}>
            {part.label} <Change kind="inr" value={part.value} />
          </span>
        ))}
      {taxNote && <span>{taxNote}</span>}
      {after && <span className={after.short ? styles.short : undefined}>{after.text}</span>}
      {charges && <span>{charges}</span>}
    </span>
  )
}

function NothingToDo({ actions, context }: { actions: QuietAction[]; context: RowContext }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  return (
    <section className={styles.noChange}>
      <button type="button" className={styles.noChangeToggle} aria-expanded={open} aria-controls={listId} onClick={() => setOpen(!open)}>
        <span>
          <strong>Nothing to do</strong>{' '}
          <span className={styles.muted}>
            · {actions.length} {actions.length === 1 ? 'holding' : 'holdings'}
          </span>
        </span>
        <ChevronDown size={18} aria-hidden className={styles.moreIcon} />
      </button>
      {open && (
        <ul id={listId} className={styles.noChangeList}>
          {actions.map((pick) => (
            <li key={pick.isin}>
              <button
                type="button"
                className={styles.quietRow}
                data-selected={pick.isin === context.selected}
                aria-haspopup="dialog"
                onClick={() => context.open(pick.isin)}
              >
                <span className={styles.tag}>{ACTION_TAG[pick.action]}</span>
                <strong>{pick.name}</strong>
                <span className={styles.muted}>{quietNote(pick)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Footer({ method }: { method: readonly string[] }) {
  return (
    <footer className={styles.footer}>
      <section aria-labelledby="today-method">
        <h2 id="today-method">How the list is made</h2>
        {method.map((line) => (
          <p key={line}>{line}</p>
        ))}
        <p>{SUGGESTION_NOTE}</p>
      </section>
      <section aria-labelledby="today-words">
        <h2 id="today-words">Words on this screen</h2>
        <dl className={styles.words}>
          {WORDS.map((entry) => (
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
