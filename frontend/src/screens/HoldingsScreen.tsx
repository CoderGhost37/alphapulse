import { Briefcase } from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import {
  useHoldingLots,
  useHoldings,
  type Holding,
  type Holdings,
  type HoldingTotals,
  type LotTerm,
  type OpenLot,
  type RealisedMatch,
  type Xirr,
} from '../api/holdings'
import { useLiveView, type LiveView } from '../api/live'
import { useCalendar } from '../api/system'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Button } from '../components/Button'
import { type Calculation, CalculationDrawer } from '../components/CalculationDrawer'
import { Card } from '../components/Card'
import { Change } from '../components/Change'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Sheet } from '../components/Sheet'
import { StatusBadge } from '../components/StatusBadge'
import { Alert, AlertDescription, AlertTitle } from '../components/ui/alert'
import { formatAsOf, formatInr, formatIstDate, formatPercent, formatQuantity, signOfDecimal } from '../lib/format'
import { liveAlerts, type Watched } from '../lib/liveAlerts'
import { atLivePrices, type LiveHolding, type LiveWithoutLots } from '../lib/livePortfolio'
import { priceLabel } from '../lib/shownPrice'
import styles from './Ledger.module.css'
import { accountName } from './ledgerLabels'
import { ASSET_CLASS_LABELS, SCHEME_CLASS_LABELS } from './taxLabels'
import { LiveAlertsCard } from './LiveAlertsCard'
import { CasImportCard } from './CasImportCard'
import { TradeFileCard } from './TradeFileCard'

const LEDGER = 'Ledger, replayed into FIFO lots'
const CLASS_NAMES: Record<string, string> = {
  equity: 'Equity',
  gold: 'Gold ETF',
  silver: 'Silver ETF',
  unclassified: 'Fund, not classified yet',
  ...SCHEME_CLASS_LABELS,
  needs_review: 'Fund, tax class needs review',
}

function label(holding: Holding): string {
  return holding.symbol ?? holding.name
}

/** Why a ledger holding disagrees with Groww, in words. Null when it agrees or is not at Groww. */
function brokerNote(holding: Holding): string | null {
  const found = holding.reconciliation
  if (found?.status !== 'unreconciled') return null
  return `Groww reported ${formatQuantity(found.broker_quantity)} units on ${formatIstDate(found.as_of)} and the open lots hold ${formatQuantity(found.lots_quantity ?? '0')}, so the sell preview is off until they agree. Upload the Groww trade export on this page to add the missing trades.`
}

/** When the price a row is valued at was set: a trade's time, or the day of a close or NAV. */
function pricedAt(holding: LiveHolding, asOf: string): string {
  return holding.live?.tradedAt ?? holding.price?.day ?? asOf
}

function priceSource(holding: LiveHolding): string {
  if (holding.live) return 'Upstox live quote'
  return holding.price?.kind === 'nav' ? 'AMFI NAV' : 'Stored Upstox daily close'
}

function noValue(title: string, name: string, reason: string): Calculation {
  return {
    title,
    result: { label: name, value: 'No value' },
    formula: 'Not computed.',
    inputs: [],
    steps: [{ description: reason, result: 'No value' }],
  }
}

function investedCalculation(holding: Holding, asOf: string): Calculation {
  return {
    title: 'Invested cost',
    result: { label: label(holding), value: formatInr(holding.invested) },
    formula: 'What the open lots still carry of their cost + what they still carry of their buying fees',
    inputs: [
      { name: 'Cost of the open lots', value: formatInr(holding.cost), source: LEDGER, asOf },
      { name: 'Buying fees of the open lots', value: formatInr(holding.fees), source: LEDGER, asOf },
    ],
    steps: [
      {
        description: 'Cost plus fees. A sell takes its share of a lot by cumulative rounding; a bonus lot costs nothing.',
        expression: `${formatInr(holding.cost)} + ${formatInr(holding.fees)}`,
        result: formatInr(holding.invested),
      },
    ],
  }
}

function valueCalculation(holding: LiveHolding): Calculation {
  const price = holding.price
  if (!price || holding.value === null) {
    return noValue('Value', label(holding), holding.missing_price ?? 'Nothing is held.')
  }
  const priceName = holding.live ? 'Last trade' : `${price.kind === 'nav' ? 'NAV' : 'Close'} on ${formatIstDate(price.day)}`
  const note = holding.live ? 'The latest trade the feed has.' : (price.stale ?? 'The latest price stored up to today.')
  return {
    title: 'Value',
    result: { label: `${label(holding)} at ${formatAsOf(pricedAt(holding, price.day))}`, value: formatInr(holding.value) },
    formula: 'quantity × price, rounded half to even to 4 places',
    inputs: [
      { name: 'Quantity in open lots', value: formatQuantity(holding.quantity), source: LEDGER, asOf: price.day },
      {
        name: priceName,
        value: formatInr(price.value),
        source: priceSource(holding),
        asOf: pricedAt(holding, price.day),
        stale: price.stale !== null,
      },
    ],
    steps: [
      {
        description: note,
        expression: `${formatQuantity(holding.quantity)} × ${formatInr(price.value)}`,
        result: formatInr(holding.value),
      },
    ],
  }
}

function gainCalculation(holding: LiveHolding, asOf: string): Calculation {
  if (holding.gain === null || holding.value === null) {
    return noValue('Unrealised gain', label(holding), holding.missing_price ?? 'Nothing is held.')
  }
  const steps = [
    {
      description: 'Value less invested cost',
      expression: `${formatInr(holding.value)} − ${formatInr(holding.invested)}`,
      result: formatInr(holding.gain, { signed: true }),
    },
  ]
  if (holding.gain_percent !== null) {
    steps.push({
      description: 'As a percent of invested cost',
      expression: `${formatInr(holding.gain, { signed: true })} ÷ ${formatInr(holding.invested)} × 100`,
      result: formatPercent(holding.gain_percent, { signed: true }),
    })
  }
  return {
    title: 'Unrealised gain',
    result: { label: label(holding), value: formatInr(holding.gain, { signed: true }) },
    formula: 'value − invested cost; percent = gain ÷ invested cost × 100',
    inputs: [
      { name: 'Value', value: formatInr(holding.value), source: priceSource(holding), asOf: pricedAt(holding, asOf) },
      { name: 'Invested cost', value: formatInr(holding.invested), source: LEDGER, asOf },
    ],
    steps,
  }
}

function weightCalculation(holding: LiveHolding, total: string | null, asOf: string): Calculation {
  if (holding.weight === null || holding.value === null || total === null) {
    return noValue('Weight', label(holding), holding.missing_price ?? 'Nothing is held.')
  }
  return {
    title: 'Weight in the portfolio',
    result: { label: label(holding), value: formatPercent(holding.weight) },
    formula: 'value ÷ total value of every priced holding × 100',
    inputs: [
      { name: 'Value', value: formatInr(holding.value), source: priceSource(holding), asOf: pricedAt(holding, asOf) },
      { name: 'Total value of priced holdings', value: formatInr(total), source: 'Every holding with a price', asOf },
    ],
    steps: [
      {
        description: 'Share of the total',
        expression: `${formatInr(holding.value)} ÷ ${formatInr(total)} × 100`,
        result: formatPercent(holding.weight),
      },
    ],
  }
}

function xirrCalculation(xirr: Xirr, name: string): Calculation {
  const inputs = xirr.flows.map((flow, index) => ({
    name: `${index + 1}. ${flow.what}`,
    value: formatInr(flow.amount, { signed: true }),
    source: flow.what === 'Value today' ? 'Value at the latest price' : LEDGER,
    asOf: flow.on,
  }))
  const formula =
    'The annual rate r with Σ amount ÷ (1 + r)^(days since the first flow ÷ 365) = 0. Money in is negative, money out and the value today positive; a dividend or IDCW payout counts gross, before TDS, and a reinvested dividend moves no money.'
  if (xirr.percent === null) {
    return { title: 'XIRR', result: { label: name, value: 'No value' }, formula, inputs, steps: [{ description: xirr.reason ?? 'No rate.', result: 'No value' }] }
  }
  return {
    title: 'XIRR',
    result: { label: name, value: formatPercent(xirr.percent, { signed: true }) },
    formula,
    inputs,
    steps: [
      {
        description: 'Flows on the same day are netted, then the rate is found by bisection inside a bracket, so it never diverges.',
        result: formatPercent(xirr.percent, { signed: true }),
      },
      {
        description: 'The flows discounted at that rate, which should be next to zero',
        result: xirr.npv_residual === null ? '–' : formatInr(xirr.npv_residual, { signed: true }),
      },
    ],
  }
}

function incomeCalculation(holding: Pick<Holding, 'income' | 'income_tds' | 'xirr'>, name: string): Calculation {
  const paid = holding.xirr.flows.filter((flow) => flow.what.startsWith('Dividend'))
  return {
    title: 'Income received',
    result: { label: name, value: formatInr(holding.income) },
    formula: 'Σ gross dividends and IDCW payouts on record. TDS is deducted from them and shown apart.',
    inputs: paid.map((flow, index) => ({ name: `${index + 1}. ${flow.what}`, value: formatInr(flow.amount), source: 'Payouts on record', asOf: flow.on })),
    steps: [
      { description: 'Gross payouts, added', expression: paid.length ? paid.map((flow) => formatInr(flow.amount)).join(' + ') : 'None entered', result: formatInr(holding.income) },
      { description: 'Tax deducted at source from them', result: formatInr(holding.income_tds) },
    ],
  }
}

function Figure({ open, name, children }: { open: () => void; name: string; children: ReactNode }) {
  return (
    <button type="button" className={styles.figure} onClick={open} aria-label={name}>
      {children}
    </button>
  )
}

type Open = (calculation: Calculation) => void

function columns(show: Open, total: string | null, asOf: string, view: LiveView, openLots: (holding: Holding) => void): readonly Column<LiveHolding>[] {
  return [
    {
      id: 'holding',
      header: 'Holding',
      cell: (holding) => (
        <div className={styles.holding}>
          {holding.isin && holding.asset_class === 'equity' ? (
            <Link to={`/dossier/${holding.isin}`} className={styles.link}>
              {holding.name}
            </Link>
          ) : (
            <span>{holding.name}</span>
          )}
          <span className={styles.codes}>
            {holding.symbol ?? (holding.amfi_code !== null ? `AMFI ${holding.amfi_code}` : holding.key)} ·{' '}
            {CLASS_NAMES[holding.asset_class] ?? holding.asset_class}
          </span>
          <span className={styles.badges}>
            {holding.price?.stale && <StatusBadge status="stale" />}
            {holding.pending_actions.length > 0 && <StatusBadge status="warning" label="Action not confirmed" />}
            {(holding.issues.length > 0 || holding.reconciliation?.status === 'unreconciled') && <StatusBadge status="unreconciled" />}
            {holding.reconciliation?.status === 'reconciled' && <StatusBadge status="ok" label="Matches Groww" />}
            {holding.open_lots === 0 && <StatusBadge status="ok" label="Sold out" />}
          </span>
          <span>
            <Button variant="ghost" onClick={() => openLots(holding)} aria-label={`Lots of ${label(holding)}`}>
              {holding.open_lots} open {holding.open_lots === 1 ? 'lot' : 'lots'}
            </Button>
          </span>
        </div>
      ),
    },
    { id: 'quantity', header: 'Quantity', numeric: true, cell: (holding) => formatQuantity(holding.quantity) },
    {
      id: 'invested',
      header: 'Invested',
      numeric: true,
      cell: (holding) => (
        <Figure open={() => show(investedCalculation(holding, asOf))} name={`Invested in ${label(holding)}, how was this calculated`}>
          {formatInr(holding.invested)}
        </Figure>
      ),
    },
    {
      id: 'value',
      header: 'Value',
      numeric: true,
      cell: (holding) => (
        <div className={styles.close}>
          <Figure open={() => show(valueCalculation(holding))} name={`Value of ${label(holding)}, how was this calculated`}>
            {holding.value === null ? <span className={styles.muted}>No value</span> : formatInr(holding.value)}
          </Figure>
          {holding.price ? (
            <>
              <span className={styles.day}>
                {holding.live ? 'Price' : holding.price.kind === 'nav' ? 'NAV' : 'Close'} {formatInr(holding.price.value)}
              </span>
              <span className={styles.day}>{holding.live ? priceLabel(holding.live, view) : formatIstDate(holding.price.day)}</span>
            </>
          ) : (
            <span className={styles.day}>No price</span>
          )}
        </div>
      ),
    },
    {
      id: 'gain',
      header: 'Unrealised gain',
      numeric: true,
      cell: (holding) => (
        <Figure open={() => show(gainCalculation(holding, asOf))} name={`Unrealised gain on ${label(holding)}, how was this calculated`}>
          {holding.gain === null ? (
            <span className={styles.muted}>–</span>
          ) : (
            <span className={styles.close}>
              <Change kind="inr" value={holding.gain} />
              {holding.gain_percent !== null && <Change kind="percent" value={holding.gain_percent} />}
            </span>
          )}
        </Figure>
      ),
    },
    {
      id: 'weight',
      header: 'Weight',
      numeric: true,
      cell: (holding) => (
        <Figure open={() => show(weightCalculation(holding, total, asOf))} name={`Weight of ${label(holding)}, how was this calculated`}>
          {holding.weight === null ? <span className={styles.muted}>–</span> : formatPercent(holding.weight, { decimals: 1 })}
        </Figure>
      ),
    },
    {
      id: 'xirr',
      header: 'XIRR',
      numeric: true,
      cell: (holding) => (
        <div className={styles.close}>
          <Figure open={() => show(xirrCalculation(holding.xirr, label(holding)))} name={`XIRR of ${label(holding)}, how was this calculated`}>
            {holding.xirr.percent === null ? <span className={styles.muted}>–</span> : <Change kind="percent" value={holding.xirr.percent} />}
          </Figure>
          {holding.payouts > 0 && (
            <Figure open={() => show(incomeCalculation(holding, label(holding)))} name={`Income received from ${label(holding)}, how was this calculated`}>
              <span className={styles.day}>Income {formatInr(holding.income)}</span>
            </Figure>
          )}
        </div>
      ),
    },
  ]
}

function unlottedColumns(view: LiveView): readonly Column<LiveWithoutLots>[] {
  return [
    {
      id: 'holding',
      header: 'Holding',
      cell: (row) => (
        <div className={styles.holding}>
          {row.asset_class === 'equity' ? (
            <Link to={`/dossier/${row.isin}`} className={styles.link}>
              {row.name}
            </Link>
          ) : (
            <span>{row.name}</span>
          )}
          <span className={styles.codes}>
            {row.symbol ?? row.isin} · {CLASS_NAMES[row.asset_class] ?? row.asset_class}
          </span>
          <span className={styles.badges}>
            <StatusBadge status="estimated" label="Lots not imported yet" />
            {row.price?.stale && <StatusBadge status="stale" />}
          </span>
        </div>
      ),
    },
    { id: 'quantity', header: 'Quantity at Groww', numeric: true, cell: (row) => formatQuantity(row.quantity) },
    {
      id: 'average',
      header: 'Groww average price',
      numeric: true,
      cell: (row) => (row.average_price === null ? '–' : formatInr(row.average_price)),
    },
    {
      id: 'value',
      header: 'Value',
      numeric: true,
      cell: (row) => (
        <div className={styles.close}>
          {row.value === null ? <span className={styles.muted}>No value</span> : formatInr(row.value)}
          {row.price ? (
            <>
              <span className={styles.day}>
                {row.live ? 'Price' : 'Close'} {formatInr(row.price.value)}
              </span>
              <span className={styles.day}>{row.live ? priceLabel(row.live, view) : formatIstDate(row.price.day)}</span>
            </>
          ) : (
            <span className={styles.day}>No price</span>
          )}
        </div>
      ),
    },
  ]
}

function UnlottedNote({ totals }: { totals: HoldingTotals }) {
  if (totals.without_lots === 0) return null
  const unpriced = totals.without_lots_unpriced
  return (
    <Alert role="note" className={styles.reconciliationNote}>
      <AlertTitle>{totals.without_lots} Groww {totals.without_lots === 1 ? 'holding needs' : 'holdings need'} trade history</AlertTitle>
      <AlertDescription>
        Groww also lists {totals.without_lots} {totals.without_lots === 1 ? 'holding' : 'holdings'} with no lots yet, worth{' '}
        <span className="tabular">{formatInr(totals.without_lots_value)}</span> at the latest prices
        {unpriced > 0 ? ` (${unpriced} without a price)` : ''}. They are left out of the figures above, and have no cost, gain or tax preview until the Groww trade export
        is imported.
      </AlertDescription>
    </Alert>
  )
}

function TotalsList({ totals, name, show }: { totals: HoldingTotals; name: string; show: Open }) {
  return (
    <dl className={styles.summary}>
      <div>
        <dt>Invested</dt>
        <dd className="tabular">{formatInr(totals.invested)}</dd>
      </div>
      <div>
        <dt>Value</dt>
        <dd className="tabular">{totals.value === null ? 'No value' : formatInr(totals.value)}</dd>
      </div>
      <div>
        <dt>Unrealised gain</dt>
        <dd>
          {totals.gain === null ? (
            '–'
          ) : (
            <span className="tabular">
              <Change kind="inr" value={totals.gain} />{' '}
              {totals.gain_percent !== null && <Change kind="percent" value={totals.gain_percent} />}
            </span>
          )}
        </dd>
      </div>
      <div>
        <dt>Income received</dt>
        <dd className="tabular">
          {formatInr(totals.income)}
          {signOfDecimal(totals.income_tds, 4) === 'up' && <span className={styles.day}> TDS {formatInr(totals.income_tds)}</span>}
        </dd>
      </div>
      <div>
        <dt>XIRR</dt>
        <dd>
          <Figure open={() => show(xirrCalculation(totals.xirr, name))} name={`XIRR of ${name}, how was this calculated`}>
            {totals.xirr.percent === null ? 'No value' : <Change kind="percent" value={totals.xirr.percent} />}
          </Figure>
        </dd>
      </div>
    </dl>
  )
}

function termText(term: LotTerm): string {
  if (term.term === null) return 'Needs review'
  return term.term === 'long' ? 'Long-term' : 'Short-term'
}

function TermBadge({ term }: { term: LotTerm }) {
  if (term.term === null) return <StatusBadge status="warning" label="Needs review" />
  return <StatusBadge status={term.term === 'long' ? 'ok' : 'estimated'} label={termText(term)} />
}

function LotItem({ lot }: { lot: OpenLot }) {
  return (
    <li className={styles.lot}>
      <span>{lot.origin}</span>
      <span className={styles.badges}>
        <TermBadge term={lot.term} />
        {lot.term.recheck_due && <StatusBadge status="warning" label="Re-check due" />}
        {lot.stt_paid ? <StatusBadge status="ok" label="STT paid" /> : null}
      </span>
      <dl>
        <div>
          <dt>Acquired</dt>
          <dd>{formatIstDate(lot.acquired_on)}</dd>
        </div>
        {lot.available_from !== lot.acquired_on && (
          <div>
            <dt>Could be sold from</dt>
            <dd>{formatIstDate(lot.available_from)}</dd>
          </div>
        )}
        <div>
          <dt>Quantity left</dt>
          <dd className="tabular">
            {formatQuantity(lot.remaining_quantity)} of {formatQuantity(lot.original_quantity)}
          </dd>
        </div>
        <div>
          <dt>Unit cost</dt>
          <dd className="tabular">{formatInr(lot.unit_cost)}</dd>
        </div>
        <div>
          <dt>Cost left, with fees</dt>
          <dd className="tabular">
            {formatInr(lot.remaining_cost)} + {formatInr(lot.remaining_fees)}
          </dd>
        </div>
        <div>
          <dt>Held</dt>
          <dd>
            {lot.months_held} {lot.months_held === 1 ? 'month' : 'months'} ({lot.days_held} days)
          </dd>
        </div>
        <div>
          <dt>Long-term from</dt>
          <dd>
            {lot.term.long_term_from === null
              ? 'No date'
              : lot.days_to_long_term === 0
                ? `${formatIstDate(lot.term.long_term_from)}, already`
                : `${formatIstDate(lot.term.long_term_from)}, in ${lot.days_to_long_term} ${lot.days_to_long_term === 1 ? 'day' : 'days'}`}
          </dd>
        </div>
        {lot.locked_until && (
          <div>
            <dt>ELSS lock</dt>
            <dd>Locked until {formatIstDate(lot.locked_until)}</dd>
          </div>
        )}
      </dl>
      {lot.term.reason && <p className={styles.hint}>{lot.term.reason}</p>}
      {lot.term.rule_code && <p className={styles.codes}>Rule {lot.term.rule_code}</p>}
    </li>
  )
}

const MATCH_COLUMNS: readonly Column<RealisedMatch>[] = [
  {
    id: 'sale',
    header: 'Sale',
    cell: (match) => (
      <div className={styles.stack}>
        <span>Sold {formatIstDate(match.sold_on)}</span>
        <span className={styles.codes}>{match.origin}</span>
      </div>
    ),
  },
  { id: 'quantity', header: 'Quantity', numeric: true, cell: (match) => formatQuantity(match.quantity) },
  { id: 'proceeds', header: 'Proceeds less fees', numeric: true, cell: (match) => `${formatInr(match.proceeds)} − ${formatInr(match.sale_fees)}` },
  { id: 'cost', header: 'Cost with fees', numeric: true, cell: (match) => `${formatInr(match.cost)} + ${formatInr(match.acquisition_fees)}` },
  { id: 'gain', header: 'Gain', numeric: true, cell: (match) => <Change kind="inr" value={match.gain} /> },
  { id: 'term', header: 'Term at sale', cell: (match) => <TermBadge term={match.term} /> },
]

function LotSheet({ holding, accountId, onClose }: { holding: Holding; accountId: number; onClose: () => void }) {
  const lots = useHoldingLots(holding.key, accountId)
  const data = lots.data
  return (
    <Sheet open onClose={onClose} title={`Lots of ${label(holding)}`}>
      <div className={styles.sheet}>
        {lots.isPending && <LoadingSkeleton shapes={['table']}>Loading the lots.</LoadingSkeleton>}
        {lots.isError && (
          <p role="alert" className={styles.error}>
            {lots.error.message}
          </p>
        )}
        {data && (
          <>
            <p className={styles.hint}>
              Terms are for a sale on {formatIstDate(data.as_of)} under the stored tax rules, as{' '}
              {data.tax_asset_class
                ? ASSET_CLASS_LABELS[data.tax_asset_class as keyof typeof ASSET_CLASS_LABELS]?.toLowerCase() ?? data.tax_asset_class
                : 'no class'}
              . {data.tax_class_reason}
            </p>
            {data.accounts.map((sheet) => (
              <section key={sheet.account.id} aria-label={`Lots in ${accountName(sheet.account)}`} className={styles.sheet}>
                <h3 className={styles.subhead}>{accountName(sheet.account)}</h3>
                {sheet.issues.map((issue) => (
                  <p key={issue} role="note" className={styles.error}>
                    {issue}
                  </p>
                ))}
                {sheet.open_lots.length === 0 ? (
                  <p className={styles.hint}>No open lot.</p>
                ) : (
                  <ul className={styles.lots} aria-label="Open lots">
                    {sheet.open_lots.map((lot) => (
                      <LotItem key={`${lot.origin}`} lot={lot} />
                    ))}
                  </ul>
                )}
                <h3 className={styles.subhead}>Realised</h3>
                <DataTable
                  caption="Realised matches"
                  columns={MATCH_COLUMNS}
                  rows={sheet.matches}
                  rowKey={(match) => `${match.sale_transaction_id}-${match.origin}`}
                  stacked
                  empty={<p className={styles.hint}>Nothing sold yet.</p>}
                />
              </section>
            ))}
          </>
        )}
      </div>
    </Sheet>
  )
}

/** Every share and ETF he holds. One with a split or bonus not entered has no close to trust. */
function heldNames(read: Holdings): Watched[] {
  return read.accounts.flatMap((account) => [
    ...account.holdings
      .filter((h) => signOfDecimal(h.quantity, 4) === 'up')
      .flatMap((h) => (h.isin === null ? [] : [{ isin: h.isin, symbol: label(h), close: h.pending_actions.length > 0 ? null : (h.price?.value ?? null) }])),
    ...account.without_lots.map((h) => ({ isin: h.isin, symbol: h.symbol ?? h.name, close: h.price?.value ?? null })),
  ])
}

export function HoldingsScreen() {
  const holdings = useHoldings()
  const [calculation, setCalculation] = useState<Calculation | null>(null)
  const [lots, setLots] = useState<{ holding: Holding; accountId: number } | null>(null)
  const view = useLiveView(useCalendar().data?.today_session ?? null)
  const read = holdings.data
  const data = useMemo(() => (read ? atLivePrices(read, view) : undefined), [read, view])
  const unlotted = useMemo(() => unlottedColumns(view), [view])
  const table = useMemo(
    () => (data ? (accountId: number) => columns(setCalculation, data.totals.value, data.as_of, view, (holding) => setLots({ holding, accountId })) : null),
    [data, view],
  )

  return (
    <Page>
      <PageHeader
        title="Holdings"
        description="Ledger positions valued at the live price while the market is open, else at the latest Upstox close, and funds at the latest AMFI NAV."
        meta={data ? <span className={styles.hint}>Read on {formatIstDate(data.as_of)} from the latest close or NAV stored by then</span> : undefined}
      />
      {holdings.isPending && <LoadingSkeleton shapes={['summary', 'table']}>Loading the holdings.</LoadingSkeleton>}
      {holdings.isError && (
        <p role="alert" className={styles.error}>
          {holdings.error.message}
        </p>
      )}
      {data && data.accounts.length === 0 && (
        <EmptyState icon={Briefcase} title="No holdings yet">
          Holdings arrive with the daily Groww sync. After the first one, upload the Groww trade export on this page so
          each holding gets its buy dates and costs.
        </EmptyState>
      )}
      {data && data.accounts.length > 0 && table && (
        <>
          {read && <LiveAlertsCard alerts={liveAlerts(heldNames(read), view)} />}
          <Card title="All accounts">
            <div className={styles.summaryHero}>
              <TotalsList totals={data.totals} name="All accounts" show={setCalculation} />
            </div>
            {data.live > 0 && (
              <p className={styles.hint}>
                {data.live} {data.live === 1 ? 'holding is' : 'holdings are'} valued at the {view.open && view.feed?.health === 'live' ? 'live price' : 'last trade'} and the rest at the latest close or NAV. XIRR stays at
                the stored closes.
              </p>
            )}
            <UnlottedNote totals={data.totals} />
            {data.totals.unpriced > 0 && (
              <p className={styles.hint}>
                {data.totals.unpriced} {data.totals.unpriced === 1 ? 'holding has' : 'holdings have'} no price and {data.totals.unpriced === 1 ? 'is' : 'are'} left out of the value and the gain.
              </p>
            )}
          </Card>
          {data.accounts.map((group) => {
            const notes = group.holdings.flatMap((holding) =>
              [holding.missing_price, holding.price?.stale ?? null, brokerNote(holding), ...holding.pending_actions, ...holding.issues]
                .filter((note): note is string => note !== null)
                .map((note) => ({ holding, note })),
            )
            const name = accountName(group.account)
            return (
              <Card key={group.account.id} title={name}>
                {group.holdings.length > 0 && (
                  <>
                    <TotalsList totals={group.totals} name={name} show={setCalculation} />
                    <DataTable
                      caption={`Holdings in ${name}`}
                      columns={table(group.account.id)}
                      rows={group.holdings}
                      rowKey={(holding) => holding.key}
                      stacked
                    />
                  </>
                )}
                {group.without_lots.length > 0 && (
                  <section aria-label={`Groww holdings in ${name} without lots`}>
                    <h3 className={styles.subhead}>At Groww, lots not imported yet</h3>
                    <p className={styles.hint}>
                      Groww&apos;s quantity and average price from its sync of {formatIstDate(group.without_lots[0].reconciliation.as_of)}, valued at the latest
                      price. Upload the Groww trade export below for their lots, cost, gain and tax preview.
                    </p>
                    <DataTable
                      caption={`Groww holdings in ${name} without lots`}
                      columns={unlotted}
                      rows={group.without_lots}
                      rowKey={(row) => row.key}
                      stacked
                    />
                  </section>
                )}
                {notes.length > 0 && (
                  <section className={styles.reasons} aria-label={`Notes on ${name}`}>
                    <h3 className={styles.subhead}>Notes</h3>
                    <ul>
                      {notes.map(({ holding, note }) => (
                        <li key={`${holding.key}-${note}`}>
                          <strong>{label(holding)}:</strong> {note}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </Card>
            )
          })}
          {data.accounts.some((group) => group.account.kind === 'demat' && group.account.institution.toLowerCase() === 'groww') && (
            <TradeFileCard />
          )}
        </>
      )}
      {data && <CasImportCard />}
      {calculation && <CalculationDrawer calculation={calculation} open onClose={() => setCalculation(null)} />}
      {lots && <LotSheet holding={lots.holding} accountId={lots.accountId} onClose={() => setLots(null)} />}
    </Page>
  )
}
