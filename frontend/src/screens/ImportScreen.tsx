import Big from 'big.js'
import { useId, useState, type FormEvent } from 'react'
import { useHoldings } from '../api/holdings'
import {
  useAccounts,
  useAddCorporateAction,
  useAddPayout,
  useDeletePayout,
  useEditPayout,
  usePayouts,
  useAddTransaction,
  useCorporateActions,
  useCreateAccount,
  useDeleteCorporateAction,
  useDeleteTransaction,
  useEditTransaction,
  useInstrumentSearch,
  useListedActions,
  useRenameAccount,
  useSchemeSearch,
  useTransactions,
  type AccountKind,
  type CorporateActionType,
  type EntryFields,
  type LedgerAccount,
  type LedgerAction,
  type LedgerInstrument,
  type LedgerScheme,
  type LedgerTransaction,
  type Payout,
  type TransactionType,
} from '../api/ledger'
import { Input } from '../components/ui/input'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { ActionFileCard } from './ActionFileCard'
import { TradeFileCard } from './TradeFileCard'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { Page } from '../components/Page'
import { PageHeader } from '../components/PageHeader'
import { Sheet } from '../components/Sheet'
import { StatusBadge } from '../components/StatusBadge'
import { formatInr, formatIstDate, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './Ledger.module.css'
import { accountName, amountOf } from './ledgerLabels'

const TYPE_NAMES: Record<TransactionType, string> = {
  buy: 'Buy',
  sell: 'Sell',
  switch_in: 'Switch in',
  switch_out: 'Switch out',
  dividend_reinvestment: 'Dividend reinvestment',
}
const SHARE_TYPES: readonly TransactionType[] = ['buy', 'sell']
const FUND_TYPES: readonly TransactionType[] = ['buy', 'sell', 'switch_in', 'switch_out', 'dividend_reinvestment']
const NOTE_LENGTH = 500
const FEES_HINT =
  'Brokerage, exchange and SEBI charges, stamp duty and GST, as on the contract note. Not STT: the Act allows no deduction for it, so tick STT paid instead. Fees add to a buy’s cost and come off a sell’s proceeds.'

function today(): string {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date())
  return parts
}

function Message({ error, saved }: { error: Error | null; saved?: string }) {
  return (
    <>
      {error && (
        <p role="alert" className={styles.error}>
          {error.message}
        </p>
      )}
      {saved !== undefined && (
        <p role="status" className={styles.saved}>
          {saved}
        </p>
      )}
    </>
  )
}

function TextField({
  label,
  value,
  onChange,
  hint,
  type = 'text',
  inputMode,
  grow = false,
  maxLength,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  hint?: string
  type?: string
  inputMode?: 'decimal' | 'numeric'
  grow?: boolean
  maxLength?: number
}) {
  const id = useId()
  const hintId = useId()
  return (
    <div className={`${styles.field} ${grow ? styles.grow : ''}`}>
      <label htmlFor={id} className={styles.label}>
        {label}
      </label>
      <Input
        id={id}
        type={type}
        inputMode={inputMode}
        className={styles.input}
        value={value}
        maxLength={maxLength}
        aria-describedby={hint ? hintId : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      {hint && (
        <p id={hintId} className={styles.hint}>
          {hint}
        </p>
      )}
    </div>
  )
}

function AccountRow({ account }: { account: LedgerAccount }) {
  const rename = useRenameAccount()
  const [editing, setEditing] = useState(false)
  const [institution, setInstitution] = useState(account.institution)
  const [number, setNumber] = useState(account.number)
  const first = account.kind === 'demat' ? 'Broker' : 'AMC'
  const second = account.kind === 'demat' ? 'Label' : 'Folio number'
  if (!editing) {
    return (
      <div className={styles.note}>
        <Button variant="ghost" onClick={() => setEditing(true)} aria-label={`Rename ${accountName(account)}`}>
          Rename
        </Button>
      </div>
    )
  }
  return (
    <form
      className={styles.noteForm}
      onSubmit={(event) => {
        event.preventDefault()
        rename.mutate({ id: account.id, institution, number }, { onSuccess: () => setEditing(false) })
      }}
    >
      <TextField label={first} value={institution} onChange={setInstitution} />
      <TextField label={second} value={number} onChange={setNumber} />
      <Button type="submit" variant="primary" disabled={rename.isPending}>
        Save
      </Button>
      <Button variant="ghost" onClick={() => setEditing(false)}>
        Cancel
      </Button>
      <Message error={rename.error} />
    </form>
  )
}

const ACCOUNT_COLUMNS: readonly Column<LedgerAccount>[] = [
  { id: 'kind', header: 'Kind', cell: (account) => (account.kind === 'demat' ? 'Demat' : 'Folio') },
  { id: 'institution', header: 'Broker or AMC', cell: (account) => account.institution },
  { id: 'number', header: 'Label or folio number', cell: (account) => account.number },
  { id: 'transactions', header: 'Transactions', numeric: true, cell: (account) => account.transactions },
  { id: 'rename', header: 'Rename', cell: (account) => <AccountRow account={account} /> },
]

function AccountsCard({ accounts }: { accounts: readonly LedgerAccount[] }) {
  const create = useCreateAccount()
  const [kind, setKind] = useState<AccountKind>('demat')
  const [institution, setInstitution] = useState('')
  const [number, setNumber] = useState('')
  const [saved, setSaved] = useState('')
  const kindId = useId()

  function submit(event: FormEvent) {
    event.preventDefault()
    create.mutate(
      { kind, institution, number },
      {
        onSuccess: (account) => {
          setSaved(`${accountName(account)} is added.`)
          setInstitution('')
          setNumber('')
        },
      },
    )
  }

  return (
    <Card
      title="Accounts"
      description="A demat is its broker and a label you choose; a folio is its AMC and folio number. No password, PIN or login is ever asked for or stored."
    >
      <DataTable
        caption="Accounts"
        columns={ACCOUNT_COLUMNS}
        rows={accounts}
        rowKey={(account) => String(account.id)}
        stacked
        empty={<p className={styles.hint}>No account yet.</p>}
      />
      <form className={styles.form} onSubmit={submit} aria-label="Add an account">
        <div className={styles.row}>
          <div className={styles.field}>
            <label htmlFor={kindId} className={styles.label}>
              Kind
            </label>
            <NativeSelect id={kindId} className={styles.select} value={kind} onChange={(event) => setKind(event.target.value as AccountKind)}>
              <option value="demat">Demat</option>
              <option value="folio">Folio</option>
            </NativeSelect>
          </div>
          <TextField label={kind === 'demat' ? 'Broker' : 'AMC'} value={institution} onChange={setInstitution} grow maxLength={100} />
          <TextField
            label={kind === 'demat' ? 'Label' : 'Folio number'}
            value={number}
            onChange={setNumber}
            grow
            maxLength={100}
            hint={kind === 'demat' ? 'A name for you, such as Main. Not the demat login.' : undefined}
          />
        </div>
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={create.isPending || !institution.trim() || !number.trim()}>
            Add account
          </Button>
        </div>
        <Message error={create.error} saved={saved} />
      </form>
    </Card>
  )
}

interface Target {
  isin?: string
  amfi_code?: number
  label: string
}

function InstrumentPicker({ chosen, onChoose, label = 'Share or ETF' }: { chosen: Target | null; onChoose: (target: LedgerInstrument) => void; label?: string }) {
  const [query, setQuery] = useState('')
  const found = useInstrumentSearch(query)
  return (
    <Picker
      label={label}
      query={query}
      onQuery={setQuery}
      error={found.error}
      chosen={chosen?.label ?? null}
      items={(found.data ?? []).map((item) => ({
        key: item.isin,
        title: item.name,
        detail: `${item.symbol ?? item.isin}${item.asset_class !== 'equity' ? ` · ${item.asset_class === 'gold' ? 'Gold ETF' : 'Silver ETF'}` : ''}${item.has_bars ? '' : ' · No bars yet'}`,
        pressed: chosen?.isin === item.isin,
        choose: () => onChoose(item),
      }))}
      searched={query.trim() !== '' && found.data !== undefined}
      empty="No share or ETF matches. Track a gold or silver ETF in Settings first."
    />
  )
}

function SchemePicker({ chosen, onChoose }: { chosen: Target | null; onChoose: (target: LedgerScheme) => void }) {
  const [query, setQuery] = useState('')
  const found = useSchemeSearch(query)
  return (
    <Picker
      label="Scheme (name or AMFI code)"
      query={query}
      onQuery={setQuery}
      error={found.error}
      chosen={chosen?.label ?? null}
      items={(found.data ?? []).map((item) => ({
        key: String(item.amfi_code),
        title: item.name,
        detail: `AMFI ${item.amfi_code} · ${item.amc}${item.category ? ` · ${item.category}` : ''}`,
        pressed: chosen?.amfi_code === item.amfi_code,
        choose: () => onChoose(item),
      }))}
      searched={query.trim() !== '' && found.data !== undefined}
      empty="No scheme matches."
    />
  )
}

function Picker({
  label,
  query,
  onQuery,
  error,
  chosen,
  items,
  searched,
  empty,
}: {
  label: string
  query: string
  onQuery: (value: string) => void
  error: Error | null
  chosen: string | null
  items: { key: string; title: string; detail: string; pressed: boolean; choose: () => void }[]
  searched: boolean
  empty: string
}) {
  const id = useId()
  return (
    <div className={styles.fieldset}>
      <div className={styles.field}>
        <label htmlFor={id} className={styles.label}>
          {label}
        </label>
        <Input id={id} type="search" autoComplete="off" className={styles.input} value={query} onChange={(event) => onQuery(event.target.value)} />
      </div>
      <Message error={error} />
      {searched && items.length === 0 && <p className={styles.hint}>{empty}</p>}
      {items.length > 0 && (
        <ul className={styles.results} aria-label={`Matches for ${label.toLowerCase()}`}>
          {items.map((item) => (
            <li key={item.key}>
              <button type="button" className={styles.result} aria-pressed={item.pressed} onClick={item.choose}>
                <span>{item.title}</span>
                <span className={styles.codes}>{item.detail}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className={styles.hint} aria-live="polite">
        {chosen ? `Chosen: ${chosen}.` : 'Pick one from the matches.'}
      </p>
    </div>
  )
}

interface EntryDraft {
  type: TransactionType
  trade_date: string
  quantity: string
  price: string
  fees: string
  stt_paid: boolean
  note: string
}

function EntryFieldsForm({ draft, onChange, types }: { draft: EntryDraft; onChange: (draft: EntryDraft) => void; types: readonly TransactionType[] }) {
  const typeId = useId()
  const sttId = useId()
  const amount = amountOf(draft.quantity, draft.price)
  const set = (patch: Partial<EntryDraft>) => onChange({ ...draft, ...patch })
  return (
    <>
      <div className={styles.row}>
        <div className={styles.field}>
          <label htmlFor={typeId} className={styles.label}>
            Type
          </label>
          <NativeSelect id={typeId} className={styles.select} value={draft.type} onChange={(event) => set({ type: event.target.value as TransactionType })}>
            {types.map((type) => (
              <option key={type} value={type}>
                {TYPE_NAMES[type]}
              </option>
            ))}
          </NativeSelect>
        </div>
        <TextField label="Trade date" type="date" value={draft.trade_date} onChange={(trade_date) => set({ trade_date })} />
      </div>
      <div className={styles.row}>
        <TextField label="Quantity" inputMode="decimal" value={draft.quantity} onChange={(quantity) => set({ quantity })} grow />
        <TextField label="Price (₹ a unit)" inputMode="decimal" value={draft.price} onChange={(price) => set({ price })} grow />
        <TextField label="Fees (₹)" inputMode="decimal" value={draft.fees} onChange={(fees) => set({ fees })} grow />
      </div>
      <p className={styles.hint}>{FEES_HINT}</p>
      <p className={styles.amount} aria-live="polite">
        Amount: {amount === null ? 'enter a quantity and a price' : `${formatInr(amount)} (quantity × price)`}
      </p>
      <label htmlFor={sttId} className={styles.check}>
        <input id={sttId} type="checkbox" checked={draft.stt_paid} onChange={(event) => set({ stt_paid: event.target.checked })} />
        STT paid on this trade
      </label>
      <TextField label="Note (optional)" value={draft.note} onChange={(note) => set({ note })} maxLength={NOTE_LENGTH} />
    </>
  )
}

function fields(draft: EntryDraft): EntryFields {
  return { ...draft, quantity: draft.quantity.trim(), price: draft.price.trim(), fees: draft.fees.trim() || '0', note: draft.note }
}

function emptyDraft(kind: AccountKind): EntryDraft {
  return { type: 'buy', trade_date: today(), quantity: '', price: '', fees: '0', stt_paid: kind === 'demat', note: '' }
}

function TransactionCard({ accounts }: { accounts: readonly LedgerAccount[] }) {
  const add = useAddTransaction()
  const [accountId, setAccountId] = useState<number | null>(accounts[0]?.id ?? null)
  const account = accounts.find((item) => item.id === accountId) ?? null
  const kind = account?.kind ?? 'demat'
  const [target, setTarget] = useState<Target | null>(null)
  const [draft, setDraft] = useState<EntryDraft>(emptyDraft(kind))
  const [saved, setSaved] = useState('')
  const accountSelect = useId()

  function chooseAccount(id: number) {
    const next = accounts.find((item) => item.id === id)
    setAccountId(id)
    setTarget(null)
    setDraft(emptyDraft(next?.kind ?? 'demat'))
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (account === null || target === null) return
    add.mutate(
      { account_id: account.id, isin: target.isin ?? null, amfi_code: target.amfi_code ?? null, ...fields(draft) },
      {
        onSuccess: (row) => {
          setSaved(`${TYPE_NAMES[row.type]} of ${formatQuantity(row.quantity)} ${row.label} on ${formatIstDate(row.trade_date)} is in the ledger, and its lots are rebuilt.`)
          setDraft({ ...emptyDraft(kind), type: draft.type, trade_date: draft.trade_date })
        },
      },
    )
  }

  if (accounts.length === 0) {
    return (
      <Card title="Add a transaction">
        <p className={styles.hint}>Add a demat account or a folio first.</p>
      </Card>
    )
  }
  return (
    <Card
      title="Add a transaction"
      description="A share or ETF goes in a demat in whole units; a fund scheme goes in a folio. The holding's lots are rebuilt with it, and a sell beyond what they hold on its date is refused with the reason. The one part of a share you can sell is the fraction a bonus or demerger allotted, which the company paid you cash for."
    >
      <form className={styles.form} onSubmit={submit} aria-label="Add a transaction">
        <div className={styles.field}>
          <label htmlFor={accountSelect} className={styles.label}>
            Account
          </label>
          <NativeSelect id={accountSelect} className={styles.select} value={accountId ?? ''} onChange={(event) => chooseAccount(Number(event.target.value))}>
            {accounts.map((item) => (
              <option key={item.id} value={item.id}>
                {accountName(item)}
              </option>
            ))}
          </NativeSelect>
        </div>
        {kind === 'demat' ? (
          <InstrumentPicker chosen={target} onChoose={(item) => setTarget({ isin: item.isin, label: item.symbol ?? item.name })} />
        ) : (
          <SchemePicker chosen={target} onChoose={(item) => setTarget({ amfi_code: item.amfi_code, label: item.name })} />
        )}
        <EntryFieldsForm draft={draft} onChange={setDraft} types={kind === 'demat' ? SHARE_TYPES : FUND_TYPES} />
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={add.isPending || target === null}>
            {add.isPending ? 'Adding…' : 'Add transaction'}
          </Button>
        </div>
        <Message error={add.error} saved={saved} />
      </form>
    </Card>
  )
}

function EditSheet({ row, kind, onClose }: { row: LedgerTransaction; kind: AccountKind; onClose: () => void }) {
  const edit = useEditTransaction()
  const [draft, setDraft] = useState<EntryDraft>({
    type: row.type,
    trade_date: row.trade_date,
    quantity: row.quantity,
    price: row.price,
    fees: row.fees,
    stt_paid: row.stt_paid,
    note: row.note ?? '',
  })
  return (
    <Sheet open onClose={onClose} title={`Edit transaction ${row.id}`}>
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault()
          edit.mutate({ id: row.id, body: fields(draft) }, { onSuccess: onClose })
        }}
      >
        <p className={styles.hint}>
          {row.label}. The account and what it holds stay; to move it, delete it and add it again.
        </p>
        <EntryFieldsForm draft={draft} onChange={setDraft} types={kind === 'demat' ? SHARE_TYPES : FUND_TYPES} />
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={edit.isPending}>
            Save
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
        </div>
        <Message error={edit.error} />
      </form>
    </Sheet>
  )
}

function DeleteButton({ name, remove }: { name: string; remove: { mutate: () => void; isPending: boolean; error: Error | null } }) {
  const [asking, setAsking] = useState(false)
  return (
    <div className={styles.stack}>
      {asking ? (
        <span className={styles.actions}>
          <Button variant="primary" disabled={remove.isPending} onClick={() => remove.mutate()} aria-label={`Confirm delete ${name}`}>
            Confirm delete
          </Button>
          <Button variant="ghost" onClick={() => setAsking(false)}>
            Keep
          </Button>
        </span>
      ) : (
        <Button variant="ghost" onClick={() => setAsking(true)} aria-label={`Delete ${name}`}>
          Delete
        </Button>
      )}
      <Message error={remove.error} />
    </div>
  )
}

function TransactionActions({ row, onEdit }: { row: LedgerTransaction; onEdit: () => void }) {
  const remove = useDeleteTransaction()
  if (!row.editable) return <span className={styles.muted}>From {row.source}</span>
  const name = `transaction ${row.id}`
  return (
    <div className={styles.stack}>
      <Button variant="ghost" onClick={onEdit} aria-label={`Edit ${name}`}>
        Edit
      </Button>
      <DeleteButton name={name} remove={{ mutate: () => remove.mutate(row.id), isPending: remove.isPending, error: remove.error }} />
    </div>
  )
}

function TransactionsCard({ accounts }: { accounts: readonly LedgerAccount[] }) {
  const rows = useTransactions()
  const [editing, setEditing] = useState<LedgerTransaction | null>(null)
  const names = new Map(accounts.map((account) => [account.id, accountName(account)]))
  const kinds = new Map(accounts.map((account) => [account.id, account.kind]))
  const columns: readonly Column<LedgerTransaction>[] = [
    {
      id: 'what',
      header: 'Transaction',
      cell: (row) => (
        <div className={styles.holding}>
          <span>
            {TYPE_NAMES[row.type]} {row.label}
          </span>
          <span className={styles.codes}>
            {formatIstDate(row.trade_date)} · {names.get(row.account_id) ?? `Account ${row.account_id}`} · #{row.id}
          </span>
          {row.note && <span className={styles.origin}>{row.note}</span>}
        </div>
      ),
    },
    { id: 'quantity', header: 'Quantity', numeric: true, cell: (row) => formatQuantity(row.quantity) },
    { id: 'price', header: 'Price', numeric: true, cell: (row) => formatInr(row.price) },
    { id: 'amount', header: 'Amount', numeric: true, cell: (row) => formatInr(row.amount) },
    { id: 'fees', header: 'Fees', numeric: true, cell: (row) => formatInr(row.fees) },
    { id: 'stt', header: 'STT', cell: (row) => (row.stt_paid ? 'Paid' : 'Not paid') },
    { id: 'actions', header: 'Change', cell: (row) => <TransactionActions row={row} onEdit={() => setEditing(row)} /> },
  ]
  return (
    <Card title="Transactions" description="Newest trade date first. Only entries made by hand can be edited here.">
      <Message error={rows.error} />
      {rows.data && (
        <DataTable
          caption="Transactions"
          columns={columns}
          rows={rows.data}
          rowKey={(row) => String(row.id)}
          stacked
          empty={<p className={styles.hint}>No transaction yet.</p>}
        />
      )}
      {editing && <EditSheet row={editing} kind={kinds.get(editing.account_id) ?? 'demat'} onClose={() => setEditing(null)} />}
    </Card>
  )
}

const COST_SHARE = /^\d{1,2}(\.\d{1,4})?$/

function ActionDelete({ action }: { action: LedgerAction }) {
  const remove = useDeleteCorporateAction()
  if (action.source !== 'manual') return <span className={styles.muted}>From {action.source}</span>
  return (
    <DeleteButton
      name={`the ${action.type} of ${action.label}`}
      remove={{ mutate: () => remove.mutate(action.id), isPending: remove.isPending, error: remove.error }}
    />
  )
}

const ACTION_COLUMNS: readonly Column<LedgerAction>[] = [
  {
    id: 'what',
    header: 'Action',
    cell: (action) => (
      <div className={styles.holding}>
        <span>
          {action.type === 'demerger'
            ? `${action.label} demerger: ${action.ratio_to} ${action.child_label} for every ${action.ratio_from} held, ${action.cost_share_percent}% of cost moved`
            : `${action.label} ${action.type} ${action.ratio_from}:${action.ratio_to}`}
        </span>
        <span className={styles.codes}>
          Ex-date {formatIstDate(action.ex_date)}
          {action.confirmed_at ? ` · confirmed ${formatIstDateTime(action.confirmed_at)}` : ''}
          {action.matched_source === 'upstox' ? ' · matches Upstox' : ''}
          {action.matched_source === 'nse_file' ? ' · matches an uploaded NSE file' : ''}
        </span>
      </div>
    ),
  },
  { id: 'delete', header: 'Delete', cell: (action) => <ActionDelete action={action} /> },
]

function CorporateActionsCard() {
  const entered = useCorporateActions()
  const add = useAddCorporateAction()
  const [target, setTarget] = useState<Target | null>(null)
  const listed = useListedActions(target?.isin ?? null)
  const [type, setType] = useState<CorporateActionType>('split')
  const [exDate, setExDate] = useState('')
  const [from, setFrom] = useState('1')
  const [to, setTo] = useState('2')
  const [child, setChild] = useState<Target | null>(null)
  const [costShare, setCostShare] = useState('')
  const [saved, setSaved] = useState('')
  const typeId = useId()
  const demerger = type === 'demerger'
  const demergerReady = child?.isin !== undefined && child.isin !== target?.isin && COST_SHARE.test(costShare)

  function changeType(next: CorporateActionType) {
    // No feed states a demerger's ratio, so none is offered: both numbers are typed in.
    if (next === 'demerger' && !demerger) {
      setFrom('')
      setTo('')
    }
    setType(next)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!target?.isin) return
    add.mutate(
      {
        isin: target.isin,
        type,
        ex_date: exDate,
        ratio_from: Number(from),
        ratio_to: Number(to),
        ...(demerger ? { child_isin: child?.isin, cost_share_percent: costShare } : {}),
      },
      {
        onSuccess: (row) =>
          setSaved(
            row.type === 'demerger'
              ? `The demerger of ${row.child_label} from ${row.label} is confirmed and the lots of both are rebuilt in every account.`
              : `The ${row.type} of ${row.label} is confirmed and every account's lots are rebuilt.`,
          ),
      },
    )
  }

  return (
    <Card
      title="Corporate actions"
      description="Confirm a split, bonus or demerger, and the lots of every account that holds the share are rebuilt: a split keeps each lot's date and cost, a bonus adds zero-cost lots dated on the ex-date, and a demerger moves part of each lot's cost to lots of the company that left. What Upstox or an uploaded NSE file lists can fill a split or bonus; a demerger's terms are in no feed, so take them from the company's notice. Nothing changes until you confirm."
    >
      <form className={styles.form} onSubmit={submit} aria-label="Confirm a corporate action">
        <InstrumentPicker label="Share" chosen={target} onChoose={(item) => setTarget({ isin: item.isin, label: item.symbol ?? item.name })} />
        {target && listed.data && (
          <section aria-label={`Splits and bonuses listed for ${target.label}`} className={styles.reasons}>
            <h3 className={styles.subhead}>What Upstox and uploaded files list</h3>
            {listed.data.length === 0 ? (
              <p className={styles.hint}>Neither Upstox's stored responses nor an uploaded NSE file lists a split or bonus for it.</p>
            ) : (
              <ul className={styles.results}>
                {listed.data.map((item) => (
                  <li key={`${item.source}-${item.type}-${item.ex_date}-${item.announced_on}-${item.ratio_from}:${item.ratio_to}`} className={styles.note}>
                    <span>
                      {item.type === 'split' ? 'Split' : 'Bonus'} {item.ratio_from}:{item.ratio_to}, ex-date {formatIstDate(item.ex_date)}, from{' '}
                      {item.source === 'upstox' ? 'Upstox' : 'an NSE file'}
                      {item.entered_id !== null ? ' (entered)' : ''}
                      {item.dispute && <span className={styles.error}> {item.dispute}.</span>}
                    </span>
                    {item.entered_id === null && (
                      <Button
                        variant="ghost"
                        onClick={() => {
                          setType(item.type)
                          setExDate(item.ex_date)
                          setFrom(String(item.ratio_from))
                          setTo(String(item.ratio_to))
                        }}
                        aria-label={`Use the ${item.type} with ex-date ${formatIstDate(item.ex_date)} from ${item.source === 'upstox' ? 'Upstox' : 'an NSE file'}`}
                      >
                        Use this
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
        <div className={styles.row}>
          <div className={styles.field}>
            <label htmlFor={typeId} className={styles.label}>
              Kind
            </label>
            <NativeSelect id={typeId} className={styles.select} value={type} onChange={(event) => changeType(event.target.value as CorporateActionType)}>
              <option value="split">Split</option>
              <option value="bonus">Bonus</option>
              <option value="demerger">Demerger</option>
            </NativeSelect>
          </div>
          <TextField label="Ex-date" type="date" value={exDate} onChange={setExDate} />
          <TextField label="For every" inputMode="numeric" value={from} onChange={setFrom} />
          <TextField label={type === 'split' ? 'Becomes' : demerger ? 'Allots' : 'Adds'} inputMode="numeric" value={to} onChange={setTo} />
        </div>
        {demerger && (
          <>
            <InstrumentPicker
              label="Share of the company that left"
              chosen={child}
              onChoose={(item) => setChild({ isin: item.isin, label: item.symbol ?? item.name })}
            />
            <div className={styles.row}>
              <TextField
                label="Cost that moves to the new shares, %"
                inputMode="decimal"
                value={costShare}
                onChange={setCostShare}
                hint="From the company's notice on the cost of acquisition after the demerger. Above 0 and below 100, up to 4 decimal places."
              />
            </div>
          </>
        )}
        <p className={styles.hint}>
          {type === 'split'
            ? `Every ${from || '…'} shares held become ${to || '…'}.`
            : demerger
              ? `Every ${from || '…'} shares of ${target?.label ?? '…'} held at the start of the ex-date receive ${to || '…'} of ${child?.label ?? '…'}, and ${costShare || '…'}% of each lot's cost moves to them. The new shares keep each lot's purchase date for tax and can be sold from the ex-date. If the shares held do not divide evenly the lots keep the fraction, and Holdings says how to enter the cash the company paid for it.`
              : `Every ${from || '…'} shares held receive ${to || '…'} new shares at no cost.`}
        </p>
        <div className={styles.actions}>
          <Button
            type="submit"
            variant="primary"
            disabled={add.isPending || !target || !exDate || !/^\d+$/.test(from) || !/^\d+$/.test(to) || (demerger && !demergerReady)}
          >
            Confirm {type}
          </Button>
        </div>
        <Message error={add.error} saved={saved} />
      </form>
      <Message error={entered.error} />
      {entered.data && (
        <DataTable
          caption="Corporate actions entered"
          columns={ACTION_COLUMNS}
          rows={entered.data}
          rowKey={(action) => String(action.id)}
          stacked
          empty={<p className={styles.hint}>No split, bonus or demerger entered.</p>}
        />
      )}
    </Card>
  )
}

const DECIMAL = /^\d+(\.\d+)?$/

/** The amount less the TDS, or null until both are plain decimals. */
function receivedOf(amount: string, tds: string): string | null {
  const gross = amount.trim()
  const deducted = tds.trim() || '0'
  if (!DECIMAL.test(gross) || !DECIMAL.test(deducted)) return null
  return new Big(gross).minus(new Big(deducted)).toFixed(4)
}

interface PayoutDraft {
  paid_on: string
  amount: string
  tds: string
}

function PayoutFieldsForm({ draft, onChange }: { draft: PayoutDraft; onChange: (draft: PayoutDraft) => void }) {
  const set = (patch: Partial<PayoutDraft>) => onChange({ ...draft, ...patch })
  const received = receivedOf(draft.amount, draft.tds)
  return (
    <>
      <div className={styles.row}>
        <TextField label="Paid on" type="date" value={draft.paid_on} onChange={(paid_on) => set({ paid_on })} />
        <TextField label="Amount (₹, gross)" inputMode="decimal" value={draft.amount} onChange={(amount) => set({ amount })} grow />
        <TextField label="TDS (₹)" inputMode="decimal" value={draft.tds} onChange={(tds) => set({ tds })} grow />
      </div>
      <p className={styles.hint}>
        The gross payout declared on the units or shares held, as the statement or the payout advice shows it, and the tax deducted at source
        from it. XIRR counts the gross amount, since TDS is tax paid for you and every other flow is before tax.
      </p>
      <p className={styles.amount} aria-live="polite">
        Received: {received === null ? 'enter the amount' : `${formatInr(received)} (amount − TDS)`}
      </p>
    </>
  )
}

function payoutBody(draft: PayoutDraft) {
  return { paid_on: draft.paid_on, amount: draft.amount.trim(), tds: draft.tds.trim() || '0' }
}

function PayoutCard({ accounts }: { accounts: readonly LedgerAccount[] }) {
  const add = useAddPayout()
  const holdings = useHoldings()
  const [picked, setPicked] = useState('')
  const [draft, setDraft] = useState<PayoutDraft>({ paid_on: today(), amount: '', tds: '0' })
  const [saved, setSaved] = useState('')
  const holdingId = useId()
  const names = new Map(accounts.map((account) => [account.id, accountName(account)]))
  const choices = (holdings.data?.accounts ?? []).flatMap((group) =>
    group.holdings.map((holding) => ({
      value: `${group.account.id}|${holding.key}`,
      accountId: group.account.id,
      isin: holding.isin,
      amfiCode: holding.amfi_code,
      label: `${holding.symbol ?? holding.name} · ${names.get(group.account.id) ?? accountName(group.account)}`,
    })),
  )
  const choice = choices.find((item) => item.value === picked) ?? null

  function submit(event: FormEvent) {
    event.preventDefault()
    if (choice === null) return
    add.mutate(
      { account_id: choice.accountId, isin: choice.isin, amfi_code: choice.amfiCode, ...payoutBody(draft) },
      {
        onSuccess: (row) => {
          setSaved(`${formatInr(row.amount)} paid on ${formatIstDate(row.paid_on)} on ${row.label} is in the ledger.`)
          setDraft({ ...draft, amount: '', tds: '0' })
        },
      },
    )
  }

  return (
    <Card
      title="Add a dividend or IDCW payout"
      description="Money a holding paid out without units moving: an IDCW payout on a scheme in a folio, or a dividend on a share or ETF in a demat. It counts in the holding's XIRR and its income received. Reinvested dividends are a transaction instead."
    >
      {holdings.isError && <Message error={holdings.error} />}
      {holdings.data && choices.length === 0 && <p className={styles.hint}>Enter a holding's purchase first; a payout belongs to a holding.</p>}
      {choices.length > 0 && (
        <form className={styles.form} onSubmit={submit} aria-label="Add a payout">
          <div className={styles.field}>
            <label htmlFor={holdingId} className={styles.label}>
              Holding
            </label>
            <NativeSelect id={holdingId} className={styles.select} value={picked} onChange={(event) => setPicked(event.target.value)}>
              <option value="">Choose a holding</option>
              {choices.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </NativeSelect>
          </div>
          <PayoutFieldsForm draft={draft} onChange={setDraft} />
          <div className={styles.actions}>
            <Button type="submit" variant="primary" disabled={add.isPending || choice === null || receivedOf(draft.amount, draft.tds) === null}>
              {add.isPending ? 'Adding…' : 'Add payout'}
            </Button>
          </div>
          <Message error={add.error} saved={saved} />
        </form>
      )}
    </Card>
  )
}

function EditPayoutSheet({ row, onClose }: { row: Payout; onClose: () => void }) {
  const edit = useEditPayout()
  const [draft, setDraft] = useState<PayoutDraft>({ paid_on: row.paid_on, amount: row.amount, tds: row.tds })
  return (
    <Sheet open onClose={onClose} title={`Edit payout ${row.id}`}>
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault()
          edit.mutate({ id: row.id, body: payoutBody(draft) }, { onSuccess: onClose })
        }}
      >
        <p className={styles.hint}>{row.label}. The account and holding stay; to move it, delete it and add it again.</p>
        <PayoutFieldsForm draft={draft} onChange={setDraft} />
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={edit.isPending}>
            Save
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
        </div>
        <Message error={edit.error} />
      </form>
    </Sheet>
  )
}

function PayoutActions({ row, onEdit }: { row: Payout; onEdit: () => void }) {
  const remove = useDeletePayout()
  if (!row.editable) return <span className={styles.muted}>From {row.source}</span>
  const name = `payout ${row.id}`
  return (
    <div className={styles.stack}>
      <Button variant="ghost" onClick={onEdit} aria-label={`Edit ${name}`}>
        Edit
      </Button>
      <DeleteButton name={name} remove={{ mutate: () => remove.mutate(row.id), isPending: remove.isPending, error: remove.error }} />
    </div>
  )
}

function PayoutsCard({ accounts }: { accounts: readonly LedgerAccount[] }) {
  const rows = usePayouts()
  const [editing, setEditing] = useState<Payout | null>(null)
  const names = new Map(accounts.map((account) => [account.id, accountName(account)]))
  const columns: readonly Column<Payout>[] = [
    {
      id: 'what',
      header: 'Payout',
      cell: (row) => (
        <div className={styles.holding}>
          <span>{row.label}</span>
          <span className={styles.codes}>
            {formatIstDate(row.paid_on)} · {names.get(row.account_id) ?? `Account ${row.account_id}`} · #{row.id}
          </span>
        </div>
      ),
    },
    { id: 'amount', header: 'Amount', numeric: true, cell: (row) => formatInr(row.amount) },
    { id: 'tds', header: 'TDS', numeric: true, cell: (row) => formatInr(row.tds) },
    { id: 'received', header: 'Received', numeric: true, cell: (row) => formatInr(row.received) },
    { id: 'actions', header: 'Change', cell: (row) => <PayoutActions row={row} onEdit={() => setEditing(row)} /> },
  ]
  return (
    <Card title="Payouts" description="Dividends and IDCW payouts, newest first. Only entries made by hand can be edited here.">
      <Message error={rows.error} />
      {rows.data && (
        <DataTable caption="Payouts" columns={columns} rows={rows.data} rowKey={(row) => String(row.id)} stacked empty={<p className={styles.hint}>No payout yet.</p>} />
      )}
      {editing && <EditPayoutSheet row={editing} onClose={() => setEditing(null)} />}
    </Card>
  )
}

const FILES = [
  {
    title: 'CAS statement',
    detail: 'A CAMS and KFintech consolidated account statement for every mutual fund folio, parsed in memory and reconciled against units per folio. The PDF and its password are not kept.',
    waits: 'Phase 0 item 4: parse one real CAS of yours with casparser, then main plan item 10.',
  },
]

export function ImportScreen() {
  const accounts = useAccounts()
  return (
    <Page>
      <PageHeader
        title="Import"
        description="Bring in what no API gives you. Upload the Groww trade export for share and ETF lots. Until the CAS import is built, enter fund accounts, transactions, payouts and corporate actions by hand; each is audited, and a transaction or action rebuilds the lots at once."
      />
      {accounts.isPending && <p className={styles.hint}>Loading the accounts.</p>}
      <Message error={accounts.error} />
      {accounts.data && (
        <>
          <AccountsCard accounts={accounts.data} />
          <TransactionCard key={accounts.data.map((account) => account.id).join(',')} accounts={accounts.data} />
          <TransactionsCard accounts={accounts.data} />
          <PayoutCard accounts={accounts.data} />
          <PayoutsCard accounts={accounts.data} />
          <CorporateActionsCard />
          <ActionFileCard />
        </>
      )}
      <TradeFileCard />
      {FILES.map((file) => (
        <Card key={file.title} title={file.title} description={file.detail}>
          <p className={styles.badges}>
            <StatusBadge status="warning" label="Needs a real file from you" />
          </p>
          <p className={styles.hint}>Waits for {file.waits}</p>
        </Card>
      ))}
    </Page>
  )
}
