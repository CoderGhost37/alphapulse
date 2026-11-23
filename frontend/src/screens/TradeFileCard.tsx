import { useState } from 'react'
import { useUploadTradeFile, type TradeImport, type TradeOutcome } from '../api/ledger'
import { Input } from '../components/ui/input'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge } from '../components/StatusBadge'
import { formatIstDate, formatQuantity } from '../lib/format'
import styles from './Ledger.module.css'

function count(n: number, one: string, many: string): string {
  return `${formatQuantity(String(n))} ${n === 1 ? one : many}`
}

function verdict(outcome: TradeOutcome, checkedOnly: boolean) {
  if (outcome.verdict === 'skipped') return <StatusBadge status="warning" label="Skipped" />
  if (outcome.verdict === 'already_imported') return <StatusBadge status="ok" label="Already imported" />
  return checkedOnly ? <StatusBadge status="estimated" label="Would import" /> : <StatusBadge status="ok" label="Imported" />
}

function columns(checkedOnly: boolean): readonly Column<TradeOutcome>[] {
  return [
    {
      id: 'instrument',
      header: 'Instrument',
      cell: (outcome) => (
        <div className={styles.holding}>
          <span>{outcome.symbol}</span>
          <span className={styles.codes}>{outcome.name}</span>
        </div>
      ),
    },
    { id: 'verdict', header: 'Result', cell: (outcome) => verdict(outcome, checkedOnly) },
    {
      id: 'trades',
      header: 'Trades on file',
      numeric: true,
      cell: (outcome) => formatQuantity(String(outcome.trades)),
    },
    {
      id: 'reason',
      header: 'What happened',
      cell: (outcome) =>
        outcome.reason ??
        (outcome.verdict === 'imported'
          ? `${count(outcome.added, 'transaction', 'transactions')} ${checkedOnly ? 'would be added' : 'added'}; its lots match Groww.`
          : 'Nothing new in this file.'),
    },
  ]
}

function Result({ result }: { result: TradeImport }) {
  const notExecuted = result.not_executed.map((item) => `${formatQuantity(String(item.rows))} ${item.status}`).join(', ')
  return (
    <>
      <p role="status" className={styles.saved}>
        {result.checked_only ? 'Checked, nothing written: ' : 'Imported: '}
        {count(result.imported, 'instrument', 'instruments')} {result.checked_only ? 'would be imported' : 'imported'} with{' '}
        {count(result.transactions_added, 'transaction', 'transactions')}, {formatQuantity(String(result.already_imported))} already
        imported, {formatQuantity(String(result.skipped))} skipped.
      </p>
      <p className={styles.hint}>
        The file covers {formatIstDate(result.period_start)} to {formatIstDate(result.period_end)} with{' '}
        {count(result.executed, 'executed trade', 'executed trades')}, checked against Groww&apos;s holdings of{' '}
        {formatIstDate(result.holdings_as_of)}.
        {notExecuted && ` Rows that did not execute were left out: ${notExecuted}.`}
        {result.earlier_files > 0 && ` Read together with ${count(result.earlier_files, 'export', 'exports')} kept earlier.`}
        {result.earlier_unreadable > 0 &&
          ` ${count(result.earlier_unreadable, 'export', 'exports')} kept earlier could not be read again.`}
      </p>
      <DataTable
        caption="Instruments in the Groww trade export"
        columns={columns(result.checked_only)}
        rows={result.instruments}
        rowKey={(outcome) => outcome.isin}
        stacked
        empty={<p className={styles.hint}>The file has no trades.</p>}
      />
    </>
  )
}

export function TradeFileCard() {
  const upload = useUploadTradeFile()
  const [file, setFile] = useState<File | null>(null)

  return (
    <Card
      title="Groww trade export"
      description="Lots need the date and cost of every buy, which Groww's holdings do not carry. Download your stocks order history from Groww as an XLSX and upload it as downloaded."
    >
      <p className={styles.hint}>
        An instrument is imported only when the exports uploaded so far account for all of it: its buys and sells, from nothing,
        never sell more than was bought and end at the quantity Groww holds. Any other is left untouched and listed with the
        reason, usually that an earlier year is missing. Upload the earlier years in any order; a trade is never added twice.
      </p>
      <form className={styles.form} aria-label="Upload a Groww trade export" onSubmit={(event) => event.preventDefault()}>
        <div className={styles.row}>
          <label className={styles.field}>
            <span className={styles.label}>Groww stocks trade export (XLSX)</span>
            <Input
              type="file"
              accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
          </label>
        </div>
        <div className={styles.actions}>
          <Button disabled={!file || upload.isPending} onClick={() => file && upload.mutate({ file, check: true })}>
            Check
          </Button>
          <Button variant="primary" disabled={!file || upload.isPending} onClick={() => file && upload.mutate({ file, check: false })}>
            {upload.isPending ? 'Reading…' : 'Import'}
          </Button>
        </div>
        {upload.isError && (
          <p role="alert" className={styles.error}>
            {upload.error.message}
          </p>
        )}
      </form>
      {upload.data && <Result result={upload.data} />}
    </Card>
  )
}
