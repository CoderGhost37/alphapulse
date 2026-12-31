import { Inbox } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { useRules, type ConditionSpec } from '../api/rules'
import {
  useConfirmAction,
  useMoveSuggestion,
  useSuggestions,
  type Suggestion,
  type SuggestionKind,
  type SuggestionState,
} from '../api/suggestions'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Textarea } from '../components/ui/textarea'
import { Button } from '../components/Button'
import { type Calculation, CalculationDrawer } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Change } from '../components/Change'
import { formatInr, formatIstDate, formatIstDateTime, formatShares } from '../lib/format'
import { BOOK_NAMES, comparisonText, describeCondition, evidenceCalculation } from './ruleLabels'
import styles from './SuggestionsScreen.module.css'

const DAY_MS = 24 * 60 * 60 * 1000
const STATES: readonly SuggestionState[] = ['open', 'snoozed', 'acted', 'dismissed']
const KINDS: readonly SuggestionKind[] = ['alert', 'rule', 'data_health', 'fund_picks']

const STATE_NAMES: Record<SuggestionState, string> = {
  open: 'Open',
  snoozed: 'Snoozed',
  acted: 'Acted',
  dismissed: 'Dismissed',
}

const KIND_NAMES: Record<SuggestionKind, string> = {
  rule: 'Rules',
  data_health: 'Data health',
  fund_picks: 'Fund picks',
  alert: 'Holdings and buys',
}

/** What a reminder's list names, by the input that is due. */
const INPUT_ITEMS: Record<string, string> = {
  amc_portfolios: 'AMCs without a file',
  groww_trades: 'Holdings without matching lots',
  rbi_policy: "RBI's page",
}

const CHANNEL_NAMES = { in_app: 'in app', telegram: 'on Telegram', grok_bot: 'to Grok Bot' } as const

type Show = (calculation: Calculation) => void

/** A split turns every `from` shares held into `to`; a bonus adds `to` new shares for every `from` held. */
function actionTerms({ type, ratio_from: from, ratio_to: to }: { type: string; ratio_from: number; ratio_to: number }): string {
  const held = from === 1 ? 'each share held' : `every ${from} shares held`
  if (type === 'split') return `${held} ${from === 1 ? 'becomes' : 'become'} ${to}`
  return `${to} new ${to === 1 ? 'share' : 'shares'} for ${held}`
}

function isLive(suggestion: Suggestion): boolean {
  return suggestion.state === 'open' || suggestion.state === 'snoozed'
}

function StateLine({ suggestion }: { suggestion: Suggestion }) {
  switch (suggestion.state) {
    case 'open':
      return null
    case 'snoozed':
      return <p className={styles.stateLine}>Snoozed until {formatIstDateTime(suggestion.snoozed_until)}.</p>
    case 'dismissed':
      return <p className={styles.stateLine}>Dismissed {formatIstDateTime(suggestion.state_changed_at)}.</p>
    case 'acted':
      return (
        <p className={styles.stateLine}>
          {suggestion.health?.reason === 'action_pending' ? 'Marked acted' : 'You acted on it, marked'}{' '}
          {formatIstDateTime(suggestion.state_changed_at)}
          {suggestion.note ? `: ${suggestion.note}` : '.'}
        </p>
      )
  }
}

function RuleWorking({ suggestion, specs, show }: { suggestion: Suggestion; specs: readonly ConditionSpec[]; show: Show }) {
  const event = suggestion.event
  if (!event) return null
  const subject = event.symbol ?? event.name
  const spec = specs.find((item) => item.kind === event.rule.condition)
  return (
    <dl className={styles.facts}>
      <div>
        <dt>Rule</dt>
        <dd>
          {event.rule.name}, version {event.rule.version}
        </dd>
      </div>
      <div>
        <dt>Condition</dt>
        <dd>{event.trigger === 'stop' ? 'Live stop reached' : spec ? describeCondition(spec, event.rule.parameters) : event.rule.condition}</dd>
      </div>
      <div>
        <dt>Book</dt>
        <dd>{BOOK_NAMES[event.rule.book]}</dd>
      </div>
      {event.rule.stop && (
        <div>
          <dt>Stop</dt>
          <dd>{formatInr(event.rule.stop)}</dd>
        </div>
      )}
      <div>
        <dt>Fired</dt>
        <dd>
          {event.traded_at
            ? `Trade at ${formatIstDateTime(event.traded_at)}`
            : `Session of ${formatIstDate(event.session)}`}, recorded {formatIstDateTime(event.recorded_at)}
        </dd>
      </div>
      <div className={styles.wide}>
        <dt>What it saw</dt>
        <dd>
          <button
            type="button"
            className={styles.figure}
            onClick={() => show(evidenceCalculation(event.evidence, event.rule.name, subject))}
            aria-label={`${event.rule.name} for ${subject} on ${formatIstDate(event.session)}, how was this calculated`}
          >
            {comparisonText(event.evidence)}
          </button>
        </dd>
      </div>
      <div>
        <dt>Name</dt>
        <dd>
          <Link to={`/dossier/${event.isin}`} className={styles.link}>
            {event.name}
          </Link>
        </dd>
      </div>
    </dl>
  )
}

function HealthWorking({ suggestion }: { suggestion: Suggestion }) {
  const health = suggestion.health
  if (!health) return null
  if (health.reason === 'job_failed') {
    return (
      <dl className={styles.facts}>
        <div>
          <dt>Job</dt>
          <dd>
            {health.job}, run {health.run_id}
          </dd>
        </div>
        <div>
          <dt>Failed</dt>
          <dd>{formatIstDateTime(health.failed_at)}</dd>
        </div>
        <div className={styles.wide}>
          <dt>Error</dt>
          <dd>
            <code className={styles.error}>{health.error}</code>
          </dd>
        </div>
        <div>
          <dt>Fix it on</dt>
          <dd>
            <Link to="/settings/system" className={styles.link}>
              System
            </Link>
          </dd>
        </div>
      </dl>
    )
  }
  if (health.reason === 'action_pending') {
    return (
      <dl className={styles.facts}>
        <div>
          <dt>Listed terms</dt>
          <dd>
            {health.type === 'split' ? 'Split' : 'Bonus'}, {actionTerms(health)}, ex-date {formatIstDate(health.ex_date)}
          </dd>
        </div>
        {health.dispute && (
          <div className={styles.wide}>
            <dt>Dispute</dt>
            <dd>{health.dispute}</dd>
          </div>
        )}
      </dl>
    )
  }
  if (health.reason === 'input_due') {
    if (health.items.length === 0) return null
    return (
      <dl className={styles.facts}>
        <div className={styles.wide}>
          <dt>{INPUT_ITEMS[health.input] ?? 'Missing'}</dt>
          <dd>
            {health.items.every((item) => /^https?:\/\//.test(item))
              ? health.items.map((item) => (
                  <a key={item} href={item} target="_blank" rel="noreferrer" className={styles.link}>
                    {item}
                  </a>
                ))
              : health.items.join(', ')}
          </dd>
        </div>
      </dl>
    )
  }
  return (
    <dl className={styles.facts}>
      <div>
        <dt>Expires</dt>
        <dd>{formatIstDateTime(health.expires_at)}</dd>
      </div>
      <div>
        <dt>Days left when reminded</dt>
        <dd className="tabular">{health.days_left}</dd>
      </div>
      <div>
        <dt>Token checked</dt>
        <dd>{formatIstDateTime(health.checked_at)}</dd>
      </div>
      <div>
        <dt>Fix it on</dt>
        <dd>
          <Link to="/settings/system" className={styles.link}>
            System
          </Link>
        </dd>
      </div>
    </dl>
  )
}

/** The figures behind an alert, as they were when it was built. */
function AlertWorking({ suggestion }: { suggestion: Suggestion }) {
  const alert = suggestion.alert
  if (!alert) return null
  switch (alert.alert) {
    case 'stop_met':
      return (
        <dl className={styles.facts}>
          <div>
            <dt>Close on {formatIstDate(alert.prices_session)}</dt>
            <dd className="tabular">{formatInr(alert.close)}</dd>
          </div>
          <div>
            <dt>50-day average</dt>
            <dd className="tabular">{formatInr(alert.ema50)}</dd>
          </div>
          <div>
            <dt>200-day average</dt>
            <dd className="tabular">{formatInr(alert.ema200)}</dd>
          </div>
          <div>
            <dt>Today sells</dt>
            <dd className="tabular">{alert.shares > 0 ? formatShares(alert.shares) : 'None yet: the sale waits'}</dd>
          </div>
          <div>
            <dt>See it on</dt>
            <dd>
              <Link to="/" className={styles.link}>
                Today
              </Link>
            </dd>
          </div>
        </dl>
      )
    case 'drop_out_risk':
      return (
        <dl className={styles.facts}>
          <div>
            <dt>Rank</dt>
            <dd className="tabular">
              {alert.rank ?? '—'}, sold past {alert.sell_rank}
            </dd>
          </div>
          {alert.traded_place != null && (
            <div>
              <dt>By traded value</dt>
              <dd className="tabular">
                {alert.traded_place} of {alert.pool}
              </dd>
            </div>
          )}
          <div>
            <dt>Read at the close of</dt>
            <dd>{formatIstDate(alert.prices_session)}</dd>
          </div>
        </dl>
      )
    case 'big_move':
      return (
        <dl className={styles.facts}>
          <div>
            <dt>Price</dt>
            <dd className="tabular">{formatInr(alert.price)}</dd>
          </div>
          <div>
            <dt>From the previous close{alert.previous_close !== null && ` of ${formatInr(alert.previous_close)}`}</dt>
            <dd>{alert.change_pct === null ? 'Not known' : <Change kind="percent" value={alert.change_pct} />}</dd>
          </div>
        </dl>
      )
    case 'buy_blocked':
      return (
        <dl className={styles.facts}>
          <div>
            <dt>Rank</dt>
            <dd className="tabular">{alert.rank}</dd>
          </div>
          <div>
            <dt>Fresh money for one slot</dt>
            <dd className="tabular">{formatInr(alert.money_needed)}</dd>
          </div>
          <div>
            <dt>Buys</dt>
            <dd className="tabular">
              {formatShares(alert.shares)} at the {formatInr(alert.limit)} limit
            </dd>
          </div>
          <div>
            <dt>Slots</dt>
            <dd className="tabular">All {alert.slots} taken</dd>
          </div>
        </dl>
      )
  }
}

function Moves({ suggestion }: { suggestion: Suggestion }) {
  const move = useMoveSuggestion()
  const confirm = useConfirmAction()
  const busy = move.isPending || confirm.isPending
  const pending = suggestion.health?.reason === 'action_pending' ? suggestion.health : null
  const [acting, setActing] = useState(false)
  const [note, setNote] = useState('')
  const noteId = useId()
  const id = suggestion.id
  const snooze = (days: number) => move.mutate({ kind: 'snooze', id, until: new Date(Date.now() + days * DAY_MS).toISOString() })

  function submit(event: FormEvent) {
    event.preventDefault()
    move.mutate({ kind: 'act', id, note: note.trim() === '' ? null : note.trim() })
  }

  return (
    <>
      {acting ? (
        <form className={styles.actForm} onSubmit={submit} aria-label={`Mark ${suggestion.headline} acted`}>
          <label htmlFor={noteId} className={styles.label}>
            What you did (optional)
          </label>
          <Textarea id={noteId} className={styles.note} rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
          <div className={styles.moves}>
            <Button type="submit" variant="primary" disabled={move.isPending}>
              Save as acted
            </Button>
            <Button variant="ghost" onClick={() => setActing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className={styles.moves} role="group" aria-label={`Moves for ${suggestion.headline}`}>
          {pending && !pending.dispute && (
            <Button variant="primary" disabled={busy} onClick={() => confirm.mutate(id)}>
              Confirm {pending.type}: {actionTerms(pending)}
            </Button>
          )}
          <Button variant="ghost" disabled={busy} onClick={() => snooze(1)}>
            Snooze 1 day
          </Button>
          <Button variant="ghost" disabled={busy} onClick={() => snooze(7)}>
            Snooze 1 week
          </Button>
          <Button variant="ghost" disabled={busy} onClick={() => move.mutate({ kind: 'dismiss', id })}>
            Dismiss
          </Button>
          <Button variant="ghost" onClick={() => setActing(true)}>
            Mark acted
          </Button>
        </div>
      )}
      {pending?.dispute && (
        <p className={styles.stateLine}>The sources disagree on the terms, so check them before the action is confirmed.</p>
      )}
      {move.isError && (
        <p role="alert" className={styles.error}>
          {move.error.message}
        </p>
      )}
      {confirm.isError && (
        <p role="alert" className={styles.error}>
          {confirm.error.message}
        </p>
      )}
    </>
  )
}

function SuggestionItem({ suggestion, specs, show }: { suggestion: Suggestion; specs: readonly ConditionSpec[]; show: Show }) {
  const headingId = useId()
  const delivered = suggestion.notifications
    .filter((n) => n.status === 'delivered')
    .map((n) => `${CHANNEL_NAMES[n.channel]} ${formatIstDateTime(n.delivered_at)}`)
  const failed = suggestion.notifications.filter((n) => n.status === 'failed')
  return (
    <li className={styles.item} aria-labelledby={headingId} data-state={suggestion.state}>
      <div className={styles.itemHead}>
        <h3 id={headingId} className={styles.headline}>
          {suggestion.headline}
        </h3>
        <span className={styles.tags}>
          <span className={styles.tag}>{KIND_NAMES[suggestion.kind]}</span>
          <span className={styles.tag} data-state={suggestion.state}>
            {STATE_NAMES[suggestion.state]}
          </span>
        </span>
      </div>
      <p className={styles.action}>{suggestion.action}</p>
      <RuleWorking suggestion={suggestion} specs={specs} show={show} />
      <HealthWorking suggestion={suggestion} />
      <AlertWorking suggestion={suggestion} />
      <StateLine suggestion={suggestion} />
      <p className={styles.delivery}>
        Built {formatIstDateTime(suggestion.created_at)}
        {delivered.length > 0 ? `; delivered ${delivered.join(', ')}.` : '.'}
      </p>
      {failed.map((n) => (
        <p key={n.channel} className={styles.delivery}>
          Not delivered {CHANNEL_NAMES[n.channel]}, last tried {formatIstDateTime(n.attempted_at)}: {n.detail}
        </p>
      ))}
      {isLive(suggestion) && <Moves suggestion={suggestion} />}
    </li>
  )
}

function Filter<Value extends string>({
  label,
  values,
  chosen,
  names,
  counts,
  onChoose,
}: {
  label: string
  values: readonly Value[]
  chosen: Value | undefined
  names: Record<Value, string>
  counts?: Record<Value, number>
  onChoose: (value: Value | undefined) => void
}) {
  return (
    <div role="group" aria-label={label} className={styles.filter}>
      <button type="button" className={styles.chip} aria-pressed={chosen === undefined} onClick={() => onChoose(undefined)}>
        All
      </button>
      {values.map((value) => (
        <button key={value} type="button" className={styles.chip} aria-pressed={chosen === value} onClick={() => onChoose(value)}>
          {names[value]}
          {counts && <> <span className="tabular">{counts[value]}</span></>}
        </button>
      ))}
    </div>
  )
}

export function SuggestionsScreen() {
  const [state, setState] = useState<SuggestionState | undefined>(undefined)
  const [kind, setKind] = useState<SuggestionKind | undefined>(undefined)
  const suggestions = useSuggestions({ state, kind })
  const rules = useRules()
  const [calculation, setCalculation] = useState<Calculation | null>(null)
  const data = suggestions.data
  const specs = rules.data?.conditions ?? []

  return (
    <Page>
      <PageHeader
        title="Alerts"
        description="What your rules, Today's alerts on your holdings and buys, and the data health checks ask you to consider, open first and newest first. Each opens the numbers behind it. You place every order yourself."
      />
      <Card title="Inbox" description="Snooze one to put it away for a while, dismiss it, or mark that you acted on it yourself.">
        <Filter label="State" values={STATES} chosen={state} names={STATE_NAMES} counts={data?.counts} onChoose={setState} />
        <Filter label="Kind" values={KINDS} chosen={kind} names={KIND_NAMES} onChoose={setKind} />
        {suggestions.isPending && <LoadingSkeleton shapes={['list']}>Loading the alerts.</LoadingSkeleton>}
        {suggestions.isError && (
          <p role="alert" className={styles.error}>
            {suggestions.error.message}
          </p>
        )}
        {data && data.suggestions.length === 0 && (
          <EmptyState icon={Inbox} title={state ? `Nothing ${STATE_NAMES[state].toLowerCase()}` : 'No alerts yet'} compact>
            <p>
              An alert arrives when one of your{' '}
              <Link to="/rules" className={styles.link}>
                rules
              </Link>{' '}
              fires, a job fails or the Upstox token nears its expiry.
            </p>
          </EmptyState>
        )}
        {data && data.suggestions.length > 0 && (
          <ul className={styles.list} aria-label="Alerts">
            {data.suggestions.map((suggestion) => (
              <SuggestionItem key={suggestion.id} suggestion={suggestion} specs={specs} show={setCalculation} />
            ))}
          </ul>
        )}
      </Card>
      {calculation && <CalculationDrawer calculation={calculation} open onClose={() => setCalculation(null)} />}
    </Page>
  )
}
