import { useState, type FormEvent } from 'react'
import { rawContentUrl } from '../api/macro'
import {
  useActionDisputes,
  useActionFiles,
  useUploadActionFile,
  type ActionDispute,
  type ActionFile,
} from '../api/ledger'
import { Input } from '../components/ui/input'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './Ledger.module.css'

type Problem = ActionFile['problems'][number]

const PROBLEM_COLUMNS: readonly Column<Problem>[] = [
  { id: 'line', header: 'Line', cell: (problem) => <span className="tabular">{problem.line}</span> },
  { id: 'symbol', header: 'Symbol', cell: (problem) => problem.symbol || 'none' },
  {
    id: 'purpose',
    header: 'Purpose',
    cell: (problem) => (
      <div className={styles.holding}>
        <span>{problem.purpose}</span>
        <span className={styles.codes}>Ex-date {problem.ex_date || 'not given'}</span>
      </div>
    ),
  },
  { id: 'reason', header: 'Why it was not used', cell: (problem) => problem.reason },
]

function count(n: number, one: string, many: string): string {
  return `${formatQuantity(String(n))} ${n === 1 ? one : many}`
}

function FileSummary({ file }: { file: ActionFile }) {
  return (
    <>
      <dl className={styles.summary}>
        <div>
          <dt>File</dt>
          <dd>
            <a href={rawContentUrl(file.artifact.id)} target="_blank" rel="noreferrer">
              {file.file_name}
            </a>
          </dd>
        </div>
        <div>
          <dt>Uploaded</dt>
          <dd>{formatIstDateTime(file.uploaded_at)}</dd>
        </div>
        <div>
          <dt>Lines</dt>
          <dd className="tabular">{formatQuantity(String(file.lines))}</dd>
        </div>
        <div>
          <dt>Bonuses and splits stored</dt>
          <dd className="tabular">{formatQuantity(String(file.added))}</dd>
        </div>
        <div>
          <dt>Already known</dt>
          <dd>
            {count(file.listed_by_upstox, 'listed by Upstox', 'listed by Upstox')},{' '}
            {count(file.already_stored, 'from an earlier file', 'from earlier files')}
          </dd>
        </div>
        <div>
          <dt>Counted, not stored</dt>
          <dd>
            {count(file.dividends, 'dividend', 'dividends')}, {count(file.other, 'other line', 'other lines')}
          </dd>
        </div>
      </dl>
      <DataTable
        caption={`Lines of ${file.file_name} not used`}
        columns={PROBLEM_COLUMNS}
        rows={file.problems}
        rowKey={(problem) => String(problem.line)}
        stacked
        empty={<p className={styles.hint}>Every bonus and split in it was read and matched.</p>}
      />
    </>
  )
}

function Disputes({ disputes }: { disputes: readonly ActionDispute[] }) {
  if (disputes.length === 0) return <p className={styles.hint}>Upstox and the files agree on every bonus and split.</p>
  return (
    <ul className={styles.results}>
      {disputes.map((dispute) => (
        <li key={`${dispute.isin}-${dispute.kind}-${dispute.statements[0]?.ex_date}`} className={styles.note}>
          <span>
            <strong>{dispute.label}</strong>: {dispute.text}.
          </span>
        </li>
      ))}
    </ul>
  )
}

export function ActionFileCard() {
  const files = useActionFiles()
  const disputes = useActionDisputes()
  const upload = useUploadActionFile()
  const [file, setFile] = useState<File | null>(null)
  const latest = upload.data ?? files.data?.[0] ?? null

  function submit(event: FormEvent) {
    event.preventDefault()
    if (file) upload.mutate(file)
  }

  return (
    <Card
      title="Older splits and bonuses from NSE"
      description="Upstox lists only the last 12 months of corporate actions. For older ones, download NSE's corporate actions CSV for equities (nseindia.com, Market Data, Corporate Filings, Corporate Actions, Equity, a date range, Download CSV) and upload it as downloaded."
    >
      <p className={styles.hint}>
        Each bonus and split for a share AlphaPulse keeps is stored and puts older EPS on one share basis. Nothing in your
        lots changes: confirm a split or bonus below for that. Dividends and other purposes are only counted. A line that
        cannot be read or matched is listed with the reason, and where Upstox and a file disagree neither is used.
      </p>
      <form className={styles.form} onSubmit={submit} aria-label="Upload an NSE corporate actions file">
        <div className={styles.row}>
          <label className={styles.field}>
            <span className={styles.label}>NSE corporate actions CSV</span>
            <Input type="file" accept=".csv,text/csv" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
          </label>
        </div>
        <div className={styles.actions}>
          <Button type="submit" variant="primary" disabled={!file || upload.isPending}>
            {upload.isPending ? 'Uploading…' : 'Upload'}
          </Button>
        </div>
        {upload.isError && (
          <p role="alert" className={styles.error}>
            {upload.error.message}
          </p>
        )}
        {upload.data && (
          <p role="status" className={styles.saved}>
            Loaded {upload.data.file_name}: {count(upload.data.added, 'split or bonus', 'splits and bonuses')} stored,{' '}
            {count(upload.data.problems.length, 'line', 'lines')} not used.
          </p>
        )}
      </form>
      {files.isError && (
        <p role="alert" className={styles.error}>
          {files.error.message}
        </p>
      )}
      {latest ? <FileSummary file={latest} /> : files.data && <p className={styles.hint}>No file uploaded yet.</p>}
      <section aria-label="Disagreements between Upstox and the files" className={styles.reasons}>
        <h3 className={styles.subhead}>Disagreements</h3>
        {disputes.isError && (
          <p role="alert" className={styles.error}>
            {disputes.error.message}
          </p>
        )}
        {disputes.data && <Disputes disputes={disputes.data} />}
      </section>
      {files.data && files.data.length > 1 && (
        <p className={styles.hint}>
          Earlier uploads:{' '}
          {files.data
            .slice(1)
            .map((item) => `${item.file_name} (${formatIstDateTime(item.uploaded_at)})`)
            .join(', ')}
          .
        </p>
      )}
    </Card>
  )
}
