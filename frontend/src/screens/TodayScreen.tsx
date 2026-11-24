import { ChevronDown, ChevronRight, Layers, ListChecks } from 'lucide-react'
import { useId, useState } from 'react'
import { usePicksToday, type PickAction, type PicksMonth, type PicksPortfolio, type PicksToday } from '../api/picks'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { Modal } from '../components/Modal'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { formatRupees } from '../lib/format'
import { PickDetail } from './PickDetail'
import { ACTION_TAG, cashSentence, countSummary, coverageLine, type GroupKind, GROUPS, isQuiet, orderLine, pricesLine, priceSentence, type QuietAction, quietNote, staleHoldingsNote } from './pickSentences'
import styles from './TodayScreen.module.css'

/** Rows shown in a group before "Show N more". */
const SHOWN = 5

export function TodayScreen() {
  const today = usePicksToday()
  const data = today.data
  const ready = data?.status === 'ready' && data.month && data.portfolio ? { ...data, month: data.month, portfolio: data.portfolio } : null
  return (
    <Page>
      <PageHeader
        title="Today"
        description={ready ? [coverageLine(ready.month), pricesLine(ready.actions)].filter(Boolean).join(' ') : undefined}
        actions={ready?.portfolio.holdings_as_of ? <StockValue value={ready.portfolio.stock_value} /> : undefined}
      />
      {today.isPending && <p role="status">Loading today’s suggestions.</p>}
      {today.isError && <LoadFailed message={today.error.message} onRetry={() => void today.refetch()} retrying={today.isFetching} />}
      {data && !ready && (
        <EmptyState icon={Layers} title="No fund list yet">
          <p>The first month of fund holdings has not been loaded yet. Suggestions appear here once it is.</p>
        </EmptyState>
      )}
      {ready && <Suggestions today={ready} />}
    </Page>
  )
}

function StockValue({ value }: { value: string }) {
  return (
    <dl className={styles.stockValue}>
      <dt>Your stock value in Groww</dt>
      <dd>{formatRupees(value)}</dd>
    </dl>
  )
}

interface Ready extends PicksToday {
  month: PicksMonth
  portfolio: PicksPortfolio
}

function Suggestions({ today }: { today: Ready }) {
  const [selected, setSelected] = useState<string | null>(null)
  const action = today.actions.find((candidate) => candidate.isin === selected) ?? null
  const summary = countSummary(today.counts)
  const quiet = today.actions.filter(isQuiet)
  const { portfolio } = today
  const stale = staleHoldingsNote(today.as_of, portfolio.holdings_as_of)
  const cash = cashSentence(today.actions)

  const row = (pick: PickAction) => ({
    selected: pick.isin === selected,
    onOpen: () => setSelected(pick.isin),
  })

  return (
    <>
      {portfolio.holdings_as_of === null && (
        <p className={styles.notice}>Your Groww holdings are not synced yet, so buys show no share counts.</p>
      )}
      {stale && <p className={styles.notice}>{stale}</p>}
      <div className={styles.overview}>
        <ListChecks size={20} aria-hidden />
        <p>
          {summary.lead && <strong>{summary.lead}</strong>}
          {summary.rest}
          {cash && ` ${cash}`}
        </p>
      </div>
      {GROUPS.map((kind) => {
        const members = today.actions.filter((pick) => pick.action === kind)
        return members.length === 0 ? null : <Group key={kind} kind={kind} members={members} portfolio={portfolio} row={row} />
      })}
      {quiet.length > 0 && <NoChange actions={quiet} row={row} />}
      {portfolio.unpriced.length > 0 && (
        <p className={styles.quietLine}>No price is on file yet for {listed(portfolio.unpriced)}, so your stock value leaves them out.</p>
      )}
      {portfolio.left_alone.length > 0 && (
        <p className={styles.quietLine}>Gold and silver ETFs stay as they are: {listed(portfolio.left_alone)}.</p>
      )}
      <Modal open={action !== null} onClose={() => setSelected(null)} title="Recommendation details">
        {action && <PickDetail action={action} month={today.month} portfolio={portfolio} />}
      </Modal>
    </>
  )
}

function listed(names: readonly string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

interface RowProps {
  selected: boolean
  onOpen: () => void
}

function rowButton(props: RowProps) {
  return {
    type: 'button' as const,
    onClick: props.onOpen,
    'data-selected': props.selected,
    'aria-haspopup': 'dialog' as const,
  }
}

function Group({ kind, members, portfolio, row }: { kind: GroupKind; members: PickAction[]; portfolio: PicksPortfolio; row: (pick: PickAction) => RowProps }) {
  const [expanded, setExpanded] = useState(false)
  const headingId = useId()
  const label = ACTION_TAG[kind]
  const shown = expanded ? members : members.slice(0, SHOWN)
  const more = members.length - SHOWN
  return (
    <section className={styles.group} aria-labelledby={headingId}>
      <header className={styles.groupHead}>
        <h2 id={headingId}>{label}</h2>
        <span className={styles.groupCount}>
          {members.length} {members.length === 1 ? 'stock' : 'stocks'}
        </span>
      </header>
      <div className={styles.list}>
        <div className={styles.columns} aria-hidden>
          <span>Company</span>
          <span>Shares and value</span>
          <span>Price to look for</span>
          <span />
        </div>
        {shown.map((pick) => {
          const order = orderLine(pick, portfolio)
          return (
            <button key={pick.isin} className={styles.row} {...rowButton(row(pick))}>
              <span className={styles.name}>
                <span className={styles.tag}>{ACTION_TAG[pick.action]}</span>
                <span>{pick.name}</span>
              </span>
              <span className={styles.order}>
                <strong>{order.lead}</strong> {order.note}
              </span>
              <span className={styles.price}>{priceSentence(pick)}</span>
              <ChevronRight size={16} aria-hidden className={styles.chevron} />
            </button>
          )
        })}
      </div>
      {more > 0 && (
        <button type="button" className={styles.more} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          <ChevronDown size={18} aria-hidden className={styles.moreIcon} />
          {expanded ? 'Show fewer' : `Show ${more} more to ${label.toLowerCase()}`}
        </button>
      )}
    </section>
  )
}

function NoChange({ actions, row }: { actions: QuietAction[]; row: (pick: PickAction) => RowProps }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  return (
    <section className={styles.noChange}>
      <button type="button" className={styles.noChangeToggle} aria-expanded={open} aria-controls={listId} onClick={() => setOpen(!open)}>
        <span>
          <strong>No change needed</strong>{' '}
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
              <button className={styles.quietRow} {...rowButton(row(pick))}>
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
