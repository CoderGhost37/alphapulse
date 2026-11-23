import { CircleCheck } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { useHoldings, type Holding, type Holdings } from '../api/holdings'
import { useConnections, useJobs } from '../api/system'
import { useTaxRules } from '../api/tax'
import { Card } from '../components/Card'
import { EmptyState } from '../components/EmptyState'
import { StatusBadge, type Status } from '../components/StatusBadge'
import { formatIstDate } from '../lib/format'
import { STATES, TODO } from './connectionLabels'
import styles from './TodayScreen.module.css'
import { holdingLabel, isHeld } from './todayHoldings'

interface Item {
  key: string
  status: Status
  title: string
  detail: ReactNode
  /** Where it is fixed, when the app has a place for it. */
  fix?: { to: string; where: string }
}

function names(rows: readonly Holding[], describe: (row: Holding) => string = holdingLabel): string {
  return rows.map(describe).join('; ')
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
}

function daysLeft(days: number | null): string {
  if (days === null) return ''
  if (days === 0) return ' It expires today.'
  if (days < 0) return ` It expired ${plural(-days, 'day', 'days')} ago.`
  return ` ${plural(days, 'day', 'days')} left.`
}

function holdingItems(rows: readonly Holding[]): Item[] {
  const held = rows.filter(isHeld)
  const items: Item[] = []
  const unpriced = held.filter((row) => row.price === null)
  if (unpriced.length > 0) {
    items.push({
      key: 'unpriced',
      status: 'error',
      title: `${plural(unpriced.length, 'holding has', 'holdings have')} no price, so the total leaves ${unpriced.length === 1 ? 'it' : 'them'} out`,
      detail: names(unpriced),
      fix: { to: '/portfolio', where: 'Portfolio' },
    })
  }
  const stale = held.filter((row) => row.price?.stale)
  if (stale.length > 0) {
    items.push({
      key: 'stale',
      status: 'stale',
      title: `${plural(stale.length, 'holding has', 'holdings have')} a price more than 7 days old`,
      detail: names(stale, (row) => `${holdingLabel(row)}, ${row.price?.kind === 'nav' ? 'NAV' : 'close'} of ${formatIstDate(row.price?.day)}`),
      fix: { to: '/portfolio', where: 'Portfolio' },
    })
  }
  for (const row of rows.filter((holding) => holding.pending_actions.length > 0)) {
    items.push({
      key: `actions-${row.key}`,
      status: 'warning',
      title: `${holdingLabel(row)}: a corporate action is not confirmed`,
      detail: row.pending_actions.join(' '),
    })
  }
  for (const row of rows.filter((holding) => holding.issues.length > 0)) {
    items.push({
      key: `issues-${row.key}`,
      status: 'error',
      title: `${holdingLabel(row)}: the ledger does not add up`,
      detail: row.issues.join(' '),
      fix: { to: '/portfolio', where: 'Portfolio, Groww trade export' },
    })
  }
  const unreconciled = rows.filter((row) => row.reconciliation?.status === 'unreconciled')
  if (unreconciled.length > 0) {
    items.push({
      key: 'unreconciled',
      status: 'unreconciled',
      title: `${plural(unreconciled.length, 'holding does', 'holdings do')} not match Groww, so the sell preview is off for ${unreconciled.length === 1 ? 'it' : 'them'}`,
      detail: names(
        unreconciled,
        (row) => `${holdingLabel(row)}, Groww ${row.reconciliation?.broker_quantity} against lots ${row.reconciliation?.lots_quantity}`,
      ),
      fix: { to: '/portfolio', where: 'Portfolio, Groww trade export' },
    })
  }
  const unsettled = held.filter((row) => row.class_confirmed === false)
  if (unsettled.length > 0) {
    items.push({
      key: 'classes',
      status: 'warning',
      title: `${plural(unsettled.length, 'scheme held has its', 'schemes held have their')} tax class to review, so the sell preview cannot estimate ${unsettled.length === 1 ? 'its' : 'their'} tax`,
      detail: `${names(unsettled)}. A SEBI category that does not settle the tax class needs one set with Set class under Scheme tax classes.`,
      fix: { to: '/settings', where: 'Settings' },
    })
  }
  return items
}

function withoutLotsItem(book: Holdings): Item | null {
  const count = book.totals.without_lots
  if (count === 0) return null
  return {
    key: 'without-lots',
    status: 'estimated',
    title: `${plural(count, 'Groww holding has', 'Groww holdings have')} no lots yet`,
    detail: 'Holdings shows their quantity and value, but no cost, gain or tax preview until the Groww trade export is imported.',
    fix: { to: '/portfolio', where: 'Portfolio' },
  }
}

function Failed({ what, error }: { what: string; error: Error }) {
  return (
    <li className={styles.attentionItem}>
      <StatusBadge status="error" label="Not checked" />
      <div className={styles.attentionText}>
        <p role="alert" className={styles.attentionTitle}>
          {what} could not be checked: {error.message}
        </p>
      </div>
    </li>
  )
}

export function AttentionCard() {
  const jobs = useJobs()
  const connections = useConnections(false)
  const holdings = useHoldings()
  const rules = useTaxRules()

  const items: Item[] = []
  const failed = jobs.data?.filter((job) => job.last_run?.status === 'failed') ?? []
  if (jobs.data && failed.length > 0) {
    items.push({
      key: 'jobs',
      status: 'error',
      title: `${failed.length} of ${jobs.data.length} jobs failed on their last run`,
      detail: failed.map((job) => job.name).join(', '),
      fix: { to: '/settings/system', where: 'Settings, System' },
    })
  }
  const upstox = connections.data?.find((connection) => connection.provider === 'upstox')
  if (upstox && upstox.state !== 'ok') {
    items.push({
      key: 'upstox',
      status: STATES[upstox.state].status,
      title: `Upstox token: ${STATES[upstox.state].label.toLowerCase()}`,
      detail: `${upstox.detail ? `${upstox.detail} ` : ''}${daysLeft(upstox.days_left).trim()} ${TODO.upstox[upstox.state] ?? ''}`.trim(),
      fix: { to: '/settings/system', where: 'Settings, System' },
    })
  }
  const groww = connections.data?.find((connection) => connection.provider === 'groww')
  if (groww && groww.state !== 'ok' && groww.state !== 'never_checked') {
    items.push({
      key: 'groww',
      status: STATES[groww.state].status,
      title: `Groww sync: ${STATES[groww.state].label.toLowerCase()}`,
      detail: `${groww.detail ? `${groww.detail} ` : ''}${TODO.groww[groww.state] ?? ''}`.trim(),
      fix: { to: '/settings/system', where: 'Settings, System' },
    })
  }
  if (holdings.data) {
    items.push(...holdingItems(holdings.data.accounts.flatMap((group) => group.holdings)))
    const unlotted = withoutLotsItem(holdings.data)
    if (unlotted) items.push(unlotted)
  }
  const review = rules.data?.rules.filter((rule) => rule.status === 'needs_review') ?? []
  if (rules.data && review.length > 0) {
    items.push({
      key: 'rules',
      status: 'warning',
      title: `${review.length} of ${rules.data.rules.length} tax rules need review`,
      detail: 'A lot under such a rule shows no term, and the sell preview does not estimate its tax.',
      fix: { to: '/settings', where: 'Settings, Tax rules' },
    })
  }

  const sources = [jobs, connections, holdings, rules]
  const pending = sources.some((query) => query.isPending)
  const errors = [
    { what: 'Jobs', query: jobs },
    { what: 'Connections', query: connections },
    { what: 'Holdings', query: holdings },
    { what: 'Tax rules', query: rules },
  ].filter(({ query }) => query.isError)

  return (
    <Card
      title="Needs attention"
      description="Failed jobs, the Upstox token, the Groww sync, holdings that do not match Groww, stale prices, unconfirmed corporate actions, tax classes to review on holdings, and tax rules that need review. Most link to where they are fixed."
    >
      {pending && <p role="status">Checking.</p>}
      {items.length + errors.length > 0 && (
        <ul className={styles.attention} aria-label="Needs attention">
          {errors.map(({ what, query }) => (
            <Failed key={what} what={what} error={query.error as Error} />
          ))}
          {items.map((item) => (
            <li key={item.key} className={styles.attentionItem}>
              <StatusBadge status={item.status} />
              <div className={styles.attentionText}>
                <p className={styles.attentionTitle}>{item.title}</p>
                {item.detail && <p className={styles.attentionDetail}>{item.detail}</p>}
                {item.fix && (
                  <Link className={styles.link} to={item.fix.to}>
                    Fix on {item.fix.where}
                  </Link>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {!pending && items.length + errors.length === 0 && (
        <EmptyState icon={CircleCheck} title="Nothing needs you" compact>
          No job failed on its last run, the Upstox token works, every holding has a fresh price, confirmed actions
          and a settled tax class, and no tax rule needs review.
        </EmptyState>
      )}
    </Card>
  )
}
