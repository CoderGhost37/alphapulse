import { PiggyBank } from 'lucide-react'
import { useId, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router'
import {
  useAdvice,
  useSetFundBucket,
  useSetGoal,
  useShortlists,
  type Advice,
  type FundBucket,
  type FundGoal,
  type FundRule,
  type HeldFund,
  type ListedFund,
  type ShortlistBucket,
  type ShortlistRole,
  type Shortlists,
} from '../api/mutualFunds'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { LoadFailed } from '../components/LoadFailed'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { formatInr, formatPercent, formatQuantity } from '../lib/format'
import styles from './MutualFundsScreen.module.css'
import {
  BUCKET_LABEL,
  VERDICT_LABEL,
  WORDS,
  alsoSentences,
  awaitingTaxClass,
  bucketChoiceLabel,
  bucketPurpose,
  costGaps,
  casConfirmedLine,
  casCoverageSentence,
  casStatementLine,
  costSentence,
  equityLine,
  evidenceLine,
  heldLine,
  horizonLine,
  leftOutLine,
  lockLine,
  legSentences,
  lockedSentence,
  navLine,
  newMoneySentence,
  optionalNote,
  partLabel,
  partNote,
  reasonSentence,
  roleLabel,
  roleTest,
  ruleLine,
  savingSentence,
  stayingSentence,
  verdictEvidence,
  whenSentence,
} from './mutualFundSentences'

const BUCKETS: readonly FundBucket[] = ['emergency', 'short', 'medium', 'long']

function bucketOf(value: string | null): FundBucket {
  return BUCKETS.find((bucket) => bucket === value) ?? 'emergency'
}

export function MutualFundsScreen() {
  const advice = useAdvice()
  const lists = useShortlists()
  return (
    <Page>
      <PageHeader
        title={WORDS.title}
        description={WORDS.lead}
        meta={lists.data ? evidenceLine(lists.data.as_of, lists.data.ter_month) : undefined}
      />
      <Card title={WORDS.yourFunds} description={WORDS.yourFundsLead}>
        {advice.isPending && <LoadingSkeleton shapes={['table']}>{WORDS.loadingAdvice}</LoadingSkeleton>}
        {advice.isError && <LoadFailed message={advice.error.message} onRetry={() => void advice.refetch()} retrying={advice.isFetching} />}
        {advice.data && <p className={styles.muted}>{casStatementLine(advice.data.cas_statement_date)}</p>}
        {advice.data && advice.data.holdings.length > 1 && <p className={styles.muted}>{WORDS.salesOrder}</p>}
        {advice.data && casCoverageSentence(advice.data) && <p className={styles.muted}>{casCoverageSentence(advice.data)}</p>}
        {advice.data && <Holdings advice={advice.data} />}
      </Card>
      <Card title={WORDS.goals} description={WORDS.goalsLead}>
        {advice.isPending && <LoadingSkeleton shapes={['form']}>{WORDS.loadingAdvice}</LoadingSkeleton>}
        {advice.data && (
          <div className={styles.goals}>
            {advice.data.goals.map((goal) => (
              <GoalForm key={`${goal.bucket}-${goal.updated_at ?? ''}`} goal={goal} />
            ))}
          </div>
        )}
      </Card>
      <section className={styles.lists} aria-labelledby="mf-shortlists">
        <h2 id="mf-shortlists">{WORDS.shortlists}</h2>
        <p className={styles.lead}>{WORDS.shortlistsLead}</p>
        {lists.isPending && <LoadingSkeleton shapes={['summary', 'table', 'table']}>{WORDS.loadingShortlists}</LoadingSkeleton>}
        {lists.isError && <LoadFailed message={lists.error.message} onRetry={() => void lists.refetch()} retrying={lists.isFetching} />}
        {lists.data && <ShortlistTabs lists={lists.data} />}
      </section>
    </Page>
  )
}

function Holdings({ advice }: { advice: Advice }) {
  const columns: Column<HeldFund>[] = [
    {
      id: 'fund',
      header: 'Fund',
      cell: (held) => (
        <div className={styles.fund}>
          <strong>{held.fund.name}</strong>
          <span className={styles.muted}>{heldLine(held)}</span>
          {held.fund.category_label && <span className={styles.muted}>{held.fund.category_label}</span>}
        </div>
      ),
    },
    {
      id: 'value',
      header: 'Value',
      numeric: true,
      cell: (held) => (
        <div className={styles.fund}>
          <span>{formatInr(held.value)}</span>
          <span className={styles.muted}>
            {formatQuantity(held.units)} units · {navLine(held)}
          </span>
        </div>
      ),
    },
    { id: 'goal', header: 'Goal', cell: (held) => <BucketPicker held={held} /> },
    {
      id: 'verdict',
      header: 'Verdict',
      cell: (held) => (
        <div className={styles.verdict}>
          <span className={styles.tag} data-verdict={held.verdict}>
            {VERDICT_LABEL[held.verdict]}
          </span>
          <p>{reasonSentence(held)}</p>
          {alsoSentences(held).map((line) => (
            <p key={line} className={styles.muted}>
              {line}
            </p>
          ))}
          <p className={styles.muted}>{verdictEvidence(advice.as_of, advice.ter_month)}</p>
          {casConfirmedLine(held) && <p className={styles.muted}>{casConfirmedLine(held)}</p>}
        </div>
      ),
    },
    {
      id: 'when',
      header: 'When',
      cell: (held) => (
        <div className={styles.verdict}>
          <p>{whenSentence(held)}</p>
          {newMoneySentence(held) && <p>{newMoneySentence(held)}</p>}
          {savingSentence(held) && <p className={styles.muted}>{savingSentence(held)}</p>}
          {stayingSentence(held) && <p className={styles.muted}>{stayingSentence(held)}</p>}
          {legSentences(held).map((line) => (
            <p key={line}>{line}</p>
          ))}
          {held.now && <p className={legSentences(held).length > 0 ? styles.muted : undefined}>{costSentence(held.now)}</p>}
          {held.now && lockedSentence(held.now) && <p className={styles.muted}>{lockedSentence(held.now)}</p>}
          {held.locks.length > 0 && (
            <ul className={styles.gaps} aria-label="Locked units">
              {held.locks.map((lock) => (
                <li key={lock.until}>{lockLine(lock)}</li>
              ))}
            </ul>
          )}
          <Gaps held={held} />
        </div>
      ),
    },
  ]
  return (
    <DataTable
      caption="Your funds"
      columns={columns}
      rows={advice.holdings}
      rowKey={(held) => `${held.account_id}-${held.fund.amfi_code}`}
      stacked
      empty={
        <EmptyState icon={PiggyBank} title={WORDS.noFunds} compact>
          <p>
            {WORDS.noFundsBody} <Link to="/portfolio">Portfolio</Link>
          </p>
        </EmptyState>
      }
    />
  )
}

function Gaps({ held }: { held: HeldFund }) {
  const costs = [held.now, ...held.legs].filter((cost) => cost !== null)
  const gaps = [...held.gaps, ...costs.flatMap(costGaps)]
  const unique = [...new Set(gaps)]
  if (unique.length === 0) return null
  return (
    <ul className={styles.gaps} aria-label="What is missing">
      {unique.map((gap) => (
        <li key={gap}>{gap}</li>
      ))}
    </ul>
  )
}

function BucketPicker({ held }: { held: HeldFund }) {
  const change = useSetFundBucket()
  const id = useId()
  return (
    <div className={styles.fund}>
      <label htmlFor={id} className={styles.muted}>
        {bucketChoiceLabel(held)}
      </label>
      <NativeSelect
        id={id}
        value={held.bucket_assumed ? '' : held.bucket}
        disabled={change.isPending}
        onChange={(event) =>
          change.mutate({ accountId: held.account_id, code: held.fund.amfi_code, bucket: event.target.value === '' ? null : bucketOf(event.target.value) })
        }
      >
        <option value="">From its category</option>
        {BUCKETS.map((bucket) => (
          <option key={bucket} value={bucket}>
            {BUCKET_LABEL[bucket]}
          </option>
        ))}
      </NativeSelect>
      {change.isError && <p role="alert" className={styles.error}>{change.error.message}</p>}
    </div>
  )
}

function GoalForm({ goal }: { goal: FundGoal }) {
  const save = useSetGoal()
  const [horizon, setHorizon] = useState(goal.horizon_assumed ? '' : (goal.horizon_years ?? ''))
  const [amount, setAmount] = useState(goal.amount ?? '')
  const ids = { horizon: useId(), amount: useId(), error: useId() }
  const emergency = goal.bucket === 'emergency'

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate({
      bucket: goal.bucket,
      body: {
        horizon_years: emergency || horizon.trim() === '' ? null : horizon.trim(),
        amount: amount.trim() === '' ? null : amount.trim(),
      },
    })
  }

  const invalid = save.isError || undefined
  return (
    <form className={styles.goal} onSubmit={submit} aria-label={`${BUCKET_LABEL[goal.bucket]} goal`}>
      <h3>{BUCKET_LABEL[goal.bucket]}</h3>
      <p className={styles.muted}>{horizonLine(goal)}</p>
      {equityLine(goal) && <p className={styles.muted}>{equityLine(goal)}</p>}
      {!emergency && (
        <label htmlFor={ids.horizon}>
          {WORDS.horizon}
          <Input
            id={ids.horizon}
            inputMode="decimal"
            value={horizon}
            placeholder={goal.horizon_assumed ? (goal.horizon_years ?? '') : ''}
            onChange={(event) => setHorizon(event.target.value)}
            aria-invalid={invalid}
            aria-describedby={save.isError ? ids.error : undefined}
          />
        </label>
      )}
      <label htmlFor={ids.amount}>
        {WORDS.amount}
        <Input id={ids.amount} inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} aria-invalid={invalid} />
      </label>
      {save.isError && (
        <p id={ids.error} role="alert" className={styles.error}>
          {save.error.message}
        </p>
      )}
      <Button type="submit" disabled={save.isPending}>
        {save.isPending ? WORDS.saving : WORDS.save}
      </Button>
    </form>
  )
}

function ShortlistTabs({ lists }: { lists: Shortlists }) {
  const [params] = useSearchParams()
  const chosen = bucketOf(params.get('goal'))
  const bucket = lists.buckets.find((item) => item.bucket === chosen) ?? lists.buckets[0]
  function href(id: FundBucket) {
    const next = new URLSearchParams(params)
    if (id === 'emergency') next.delete('goal')
    else next.set('goal', id)
    return { search: next.toString() }
  }
  return (
    <>
      <p className={styles.lead}>{ruleLine(lists.rule)}</p>
      <nav className={styles.tabs} aria-label="Goals">
        <ul>
          {lists.buckets.map((item) => (
            <li key={item.bucket}>
              <Link to={href(item.bucket)} className={styles.tab} aria-current={item.bucket === bucket?.bucket ? 'page' : undefined} replace>
                {BUCKET_LABEL[item.bucket]}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      {bucket && <BucketLists bucket={bucket} rule={lists.rule} />}
      <aside className={styles.notJudged} aria-labelledby="mf-not-judged">
        <h3 id="mf-not-judged">{WORDS.notConsideredTitle}</h3>
        <ul>
          {WORDS.notConsidered.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </aside>
    </>
  )
}

function BucketLists({ bucket, rule }: { bucket: ShortlistBucket; rule: FundRule }) {
  return (
    <div className={styles.bucket}>
      <p>{bucketPurpose(bucket, rule)}</p>
      {bucket.parts.map((part) => (
        <div key={part.part} className={styles.part}>
          {partLabel(part.part) && <h3>{partLabel(part.part)}</h3>}
          {partNote(part) && <p className={styles.note}>{partNote(part)}</p>}
          {part.roles.map((role) => (
            <RoleList key={role.key} role={role} />
          ))}
        </div>
      ))}
    </div>
  )
}

const LIST_COLUMNS: readonly Column<ListedFund>[] = [
  {
    id: 'fund',
    header: 'Fund',
    cell: (fund) => (
      <div className={styles.fund}>
        <strong>{fund.name}</strong>
        <span className={styles.muted}>AMFI {fund.amfi_code}</span>
      </div>
    ),
  },
  { id: 'ter', header: 'TER a year', numeric: true, cell: (fund) => formatPercent(fund.ter_pct) },
  { id: 'one', header: '1 year', numeric: true, cell: (fund) => formatPercent(fund.return_1y_pct, { signed: true }) },
  { id: 'three', header: '3 years, a year', numeric: true, cell: (fund) => formatPercent(fund.cagr_3y_pct, { signed: true }) },
  { id: 'five', header: '5 years, a year', numeric: true, cell: (fund) => formatPercent(fund.cagr_5y_pct, { signed: true }) },
  { id: 'worst', header: 'Worst 12 months', numeric: true, cell: (fund) => formatPercent(fund.worst_12_months_pct, { signed: true }) },
  { id: 'months', header: 'Months of NAVs', numeric: true, cell: (fund) => String(fund.whole_months) },
]

function RoleList({ role }: { role: ShortlistRole }) {
  const heading = useId()
  const waiting = awaitingTaxClass(role)
  const leftOut = leftOutLine(role)
  return (
    <section className={styles.role} aria-labelledby={heading}>
      <h4 id={heading}>{roleLabel(role)}</h4>
      <p className={styles.muted}>{roleTest(role)}</p>
      {optionalNote(role) && <p className={styles.note}>{optionalNote(role)}</p>}
      {role.ranking === 'cost' && <p className={styles.note}>{WORDS.pastReturns}</p>}
      <DataTable
        caption={roleLabel(role)}
        labelledBy={heading}
        columns={LIST_COLUMNS}
        rows={role.funds}
        rowKey={(fund) => String(fund.amfi_code)}
        stacked
        empty={<p className={styles.none}>{WORDS.noneShown}</p>}
      />
      {waiting && (
        <div className={styles.waiting}>
          <p>{waiting}</p>
          <ul>
            {role.awaiting_tax_class.map((fund) => (
              <li key={fund.amfi_code}>
                {fund.name} · TER {formatPercent(fund.ter_pct)}
              </li>
            ))}
          </ul>
        </div>
      )}
      {leftOut && <p className={styles.muted}>{leftOut}</p>}
    </section>
  )
}
