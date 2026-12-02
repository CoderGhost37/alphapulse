import { useTaxRules, type TaxAssetClass, type TaxRule } from '../api/tax'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Card } from '../components/Card'
import { StatusBadge } from '../components/StatusBadge'
import { formatInr, formatIstDate, formatRate } from '../lib/format'
import styles from './Settings.module.css'
import { ASSET_CLASS_LABELS, dayBefore } from './taxLabels'

function termText(rule: TaxRule): string {
  if (rule.term === null) return 'Treatment not settled'
  const term = rule.term === 'short' ? 'Short-term' : 'Long-term'
  if (rule.rate_kind === 'slab') return `${term} at slab rates`
  const rate = `${term} at ${formatRate(rule.rate_percent)}`
  const indexed = rule.indexation ? ' with indexation' : ''
  const exempt = rule.exemption ? `, on gains above ${formatInr(rule.exemption)} a year` : ''
  return `${rate}${indexed}${exempt}`
}

function periodText(rule: TaxRule): string {
  if (rule.long_term_after_months === null) {
    return rule.term === null ? 'Holding period not settled' : 'Short-term however long it is held'
  }
  return `Long-term when held more than ${rule.long_term_after_months} months`
}

function range(from: string | null, before: string | null): string {
  if (from && before) return `from ${formatIstDate(from)} to ${formatIstDate(dayBefore(before))}`
  if (from) return `from ${formatIstDate(from)}`
  if (before) return `to ${formatIstDate(dayBefore(before))}`
  return 'on any date'
}

function datesText(rule: TaxRule): string {
  const transfers = `Transfers ${range(rule.transfer_from, rule.transfer_before)}`
  if (!rule.acquired_from && !rule.acquired_before) return `${transfers}.`
  return `${transfers}, of units bought ${range(rule.acquired_from, rule.acquired_before)}.`
}

function host(url: string): string {
  return new URL(url).hostname.replace(/^www\./, '')
}

function RuleItem({ rule }: { rule: TaxRule }) {
  return (
    <li className={styles.rule}>
      <div className={styles.ruleHead}>
        <span className={styles.ruleTitle}>{termText(rule)}</span>
        {rule.status === 'verified' ? (
          <StatusBadge status="ok" label={`Verified ${formatIstDate(rule.verified_on)}`} />
        ) : (
          <StatusBadge status="warning" label="Needs review" />
        )}
        {rule.recheck_due_since && (
          <StatusBadge status="stale" label={`Re-check due since ${formatIstDate(rule.recheck_due_since)}`} />
        )}
      </div>
      <p className={styles.note}>
        {periodText(rule)}. {datesText(rule)}
      </p>
      <p className={styles.hint}>Section {rule.section}</p>
      {rule.review_reason && <p className={styles.warning}>{rule.review_reason}</p>}
      {rule.note && <p className={styles.hint}>{rule.note}</p>}
      <details className={styles.sources}>
        <summary>
          {rule.sources.length} {rule.sources.length === 1 ? 'source' : 'sources'}
        </summary>
        <ul>
          {rule.sources.map((source, index) => (
            <li key={`${source.url}-${index}`}>
              <a href={source.url} target="_blank" rel="noreferrer">
                {host(source.url)}
              </a>
              <blockquote>{source.passage}</blockquote>
            </li>
          ))}
        </ul>
      </details>
    </li>
  )
}

export function TaxRulesCard() {
  const rules = useTaxRules()
  const groups = new Map<TaxAssetClass, TaxRule[]>()
  for (const rule of rules.data?.rules ?? []) {
    groups.set(rule.asset_class, [...(groups.get(rule.asset_class) ?? []), rule])
  }
  const review = rules.data?.rules.filter((rule) => rule.status === 'needs_review').length ?? 0
  return (
    <Card
      title="Tax rules"
      description="The capital-gains rules the sell preview will use, each dated by transfer date and cited to an official page. A rule that needs review is never used to estimate tax. Read only: a rule changes with a new seed."
    >
      {rules.isPending && <LoadingSkeleton shapes={['table']}>Loading the tax rules.</LoadingSkeleton>}
      {rules.isError && (
        <p role="alert" className={styles.error}>
          {rules.error.message}
        </p>
      )}
      {rules.data && rules.data.rules.length === 0 && (
        <p className={styles.warning}>
          No tax rules are stored yet. Run <code>alphapulse tax seed-rules</code> to write the {rules.data.seeded} rules.
        </p>
      )}
      {rules.data && rules.data.rules.length > 0 && (
        <p className={styles.note}>
          {rules.data.rules.length} rules, {rules.data.rules.length - review} verified and {review} needing review.
        </p>
      )}
      {[...groups].map(([assetClass, items]) => (
        <section key={assetClass} className={styles.ruleGroup} aria-label={ASSET_CLASS_LABELS[assetClass]}>
          <h3 className={styles.subheading}>{ASSET_CLASS_LABELS[assetClass]}</h3>
          <ul className={styles.rules} aria-label={`${ASSET_CLASS_LABELS[assetClass]} rules`}>
            {items.map((rule) => (
              <RuleItem key={rule.code} rule={rule} />
            ))}
          </ul>
        </section>
      ))}
    </Card>
  )
}
