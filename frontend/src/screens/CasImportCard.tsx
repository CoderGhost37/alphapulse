import { useEffect, useRef, useState } from 'react'
import { useCasImports, useUploadCas, type CasImport, type CasImportRecord, type CasScheme, type CasSecret } from '../api/cas'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { StatusBadge } from '../components/StatusBadge'
import { Input } from '../components/ui/input'
import { formatIstDate, formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './Ledger.module.css'

function count(n: number, one: string, many: string): string {
  return `${formatQuantity(String(n))} ${n === 1 ? one : many}`
}

function verdict(scheme: CasScheme, checkedOnly: boolean) {
  if (scheme.verdict === 'blocked') return <StatusBadge status="warning" label="Blocked" />
  if (scheme.verdict === 'already_imported') return <StatusBadge status="ok" label="Already imported" />
  return checkedOnly ? <StatusBadge status="estimated" label="Would import" /> : <StatusBadge status="ok" label="Imported" />
}

function happened(scheme: CasScheme, checkedOnly: boolean): string {
  if (scheme.verdict === 'blocked') return scheme.reasons.join(' ')
  if (scheme.verdict === 'already_imported') return 'Nothing new in this statement.'
  const added = count(scheme.added, 'transaction', 'transactions')
  return `${added} ${checkedOnly ? 'would be added' : 'added'}; its lots hold ${formatQuantity(scheme.closing_units)} units, as the statement does.`
}

function columns(checkedOnly: boolean): readonly Column<CasScheme>[] {
  return [
    {
      id: 'scheme',
      header: 'Scheme',
      cell: (scheme) => (
        <div className={styles.holding}>
          <span>{scheme.name}</span>
          <span className={styles.codes}>
            {scheme.amc}, folio {scheme.folio}
          </span>
        </div>
      ),
    },
    { id: 'verdict', header: 'Result', cell: (scheme) => verdict(scheme, checkedOnly) },
    {
      id: 'units',
      header: 'Closing units',
      numeric: true,
      cell: (scheme) => formatQuantity(scheme.closing_units),
    },
    {
      id: 'reason',
      header: 'What happened',
      cell: (scheme) => (
        <>
          {happened(scheme, checkedOnly)}
          {scheme.notes.map((note) => (
            <span key={note} className={styles.hint}>
              {' '}
              {note}
            </span>
          ))}
        </>
      ),
    },
  ]
}

function Result({ result }: { result: CasImport }) {
  const checked = result.checked_only
  const from = result.period_from ? formatIstDate(result.period_from) : 'an unread date'
  return (
    <>
      <p role="status" className={styles.saved}>
        {checked ? 'Checked, nothing written: ' : 'Imported: '}
        {count(result.imported, 'scheme', 'schemes')} {checked ? 'would be imported' : 'imported'} with{' '}
        {count(result.transactions_added, 'transaction', 'transactions')}, {formatQuantity(String(result.already_imported))} already
        imported, {formatQuantity(String(result.blocked))} blocked.
      </p>
      <p className={styles.hint}>
        A {result.file_type} statement from {from} to {formatIstDate(result.period_to)}, {count(result.folios, 'folio', 'folios')}. Read by{' '}
        {result.parser}.{checked && result.blocked === 0 && ' Import it to store these rows.'}
        {checked && result.blocked > 0 && ' A blocked scheme is left untouched; import stores the others.'}
      </p>
      {result.warnings.map((warning) => (
        <p key={warning} role="note" className={styles.error}>
          {warning}
        </p>
      ))}
      <DataTable
        caption="Schemes in the statement"
        columns={columns(checked)}
        rows={result.schemes}
        rowKey={(scheme) => `${scheme.folio}-${scheme.isin ?? scheme.name}`}
        stacked
        empty={<p className={styles.hint}>The statement lists no scheme.</p>}
      />
    </>
  )
}

function LastImport({ record }: { record: CasImportRecord }) {
  return (
    <div>
      <p className={styles.hint}>
        Last imported {formatIstDateTime(record.imported_at)}: a statement to {formatIstDate(record.period_to)}, {count(record.imported, 'scheme', 'schemes')}{' '}
        imported, {formatQuantity(String(record.already_imported))} already imported, {formatQuantity(String(record.blocked))} blocked.
      </p>
      {record.blocked_schemes.length > 0 && (
        <ul aria-label="Schemes the last import blocked" className={styles.hint}>
          {record.blocked_schemes.map((scheme) => (
            <li key={`${scheme.amc}-${scheme.name}`}>
              <strong>{scheme.name}</strong> ({scheme.amc}): {scheme.reasons.join(' ')}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

export function CasImportCard() {
  const [file, setFile] = useState<File | null>(null)
  const [password, setPassword] = useState('')
  // A new key empties the file input once the statement is no longer needed.
  const [picker, setPicker] = useState(0)
  const holder = useRef<CasSecret | null>(null)
  useEffect(() => {
    holder.current = file && password ? { file, password } : null
    // Emptied when the card lets go of them or closes, so the cached mutation keeps neither.
    return () => {
      holder.current = null
    }
  }, [file, password])
  const upload = useUploadCas(holder)
  const imports = useCasImports()
  const checked = upload.data?.checked_only ? upload.data : null
  const ready = file !== null && password !== '' && !upload.isPending

  function changed() {
    upload.reset()
  }

  function release() {
    setFile(null)
    setPassword('')
    setPicker((n) => n + 1)
  }

  return (
    <Card
      title="Mutual fund statement (CAS)"
      description="Groww's API has no mutual funds, so fund units come from a CAMS and KFintech Detailed CAS, which lists every transaction in every folio."
    >
      <p className={styles.hint}>
        Request it on the CAMS website under Statements, CAS: choose CAMS+KFintech, Detailed (with transactions), the period since inception,
        and a password you choose. Upload the PDF exactly as it arrives by email; a printed or re-saved copy cannot be read. The PDF and the
        password stay in memory while it is read and are never kept.
      </p>
      <p className={styles.hint}>
        A scheme is imported only when its transactions account for all of it: its lots, from nothing, end at exactly the units the statement
        closes with. Any other scheme is left untouched and listed with the reason, such as a gift, a merger, a segregated portfolio or a
        statement that starts after the first purchase. Uploading a later statement adds only what is new.
      </p>
      {imports.data?.[0] && <LastImport record={imports.data[0]} />}
      <form className={styles.form} aria-label="Upload a CAS" onSubmit={(event) => event.preventDefault()}>
        <div className={styles.row}>
          <label className={styles.field}>
            <span className={styles.label}>Detailed CAS (PDF)</span>
            <Input
              key={picker}
              type="file"
              accept=".pdf,application/pdf"
              onChange={(event) => {
                setFile(event.target.files?.[0] ?? null)
                changed()
              }}
            />
          </label>
          <label className={styles.field}>
            <span className={styles.label}>Statement password</span>
            <Input
              type="password"
              autoComplete="off"
              value={password}
              onChange={(event) => {
                setPassword(event.target.value)
                changed()
              }}
            />
          </label>
        </div>
        <div className={styles.actions}>
          <Button disabled={!ready} onClick={() => upload.mutate({ check: true })}>
            {upload.isPending && !checked ? 'Reading…' : 'Check'}
          </Button>
          <Button
            variant="primary"
            disabled={!ready || checked === null}
            onClick={() => checked && upload.mutate({ check: false, digest: checked.digest }, { onSuccess: release })}
          >
            {upload.isPending && checked ? 'Importing…' : 'Import'}
          </Button>
        </div>
        {checked === null && !upload.data && <p className={styles.hint}>Check the statement first; Import then stores what the check showed.</p>}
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
