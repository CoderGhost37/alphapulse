import { useId, useState, type FormEvent } from 'react'
import {
  useClearSchemeClass,
  useSchemeClasses,
  useSetSchemeClass,
  type SchemeClass,
  type SchemeOverrideIn,
  type SchemeTaxClass,
} from '../api/tax'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { NativeSelect } from '../components/ui/native-select'
import { Textarea } from '../components/ui/textarea'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { Sheet } from '../components/Sheet'
import { formatIstDateTime, formatQuantity } from '../lib/format'
import styles from './Settings.module.css'
import { OVERRIDE_CLASSES, SCHEME_CLASSES, SCHEME_CLASS_LABELS } from './taxLabels'

type OverrideClass = SchemeOverrideIn['tax_class']

const PLAN_LABELS: Record<NonNullable<SchemeClass['plan']>, string> = { direct: 'Direct plan', regular: 'Regular plan' }

// AMFI repeats a scheme's name across its plans and options, so they tell the rows apart.
function variant(row: SchemeClass): string {
  const parts = [row.plan && PLAN_LABELS[row.plan], row.option].filter(Boolean)
  return parts.length > 0 ? `${parts.join(', ')}. ` : ''
}

export function SchemeClassesCard() {
  const [taxClass, setTaxClass] = useState<SchemeTaxClass | null>(null)
  // Cursors of the pages before the current one, so Previous can step back.
  const [pages, setPages] = useState<(number | null)[]>([null])
  const after = pages[pages.length - 1] ?? null
  const schemes = useSchemeClasses({ taxClass, after })
  const [editing, setEditing] = useState<SchemeClass | null>(null)
  const filterId = useId()

  const columns: readonly Column<SchemeClass>[] = [
    {
      id: 'scheme',
      header: 'Scheme',
      cell: (row) => (
        <span className={styles.wrap}>
          {row.name}
          <span className={styles.hint}>
            {variant(row)}AMFI code {row.amfi_code}. SEBI category: {row.basis || 'none given'}.
          </span>
        </span>
      ),
    },
    {
      id: 'class',
      header: 'Tax class',
      cell: (row) => (
        <span className={styles.wrap}>
          {SCHEME_CLASS_LABELS[row.tax_class]}
          {row.override_class && ` (override: ${row.override_reason})`}
          {row.lock_in_months != null && `. Locked in for ${row.lock_in_months} months after allotment.`}
          <span className={styles.hint}>{row.override_class ? `From the category: ${SCHEME_CLASS_LABELS[row.derived_class]}` : row.derived_reason}</span>
        </span>
      ),
    },
    {
      id: 'edit',
      header: '',
      cell: (row) => (
        <Button variant="ghost" onClick={() => setEditing(row)} aria-label={`Set the class of ${row.name}`}>
          Set class
        </Button>
      ),
    },
  ]

  function filter(value: string) {
    setTaxClass(SCHEME_CLASSES.find((key) => key === value) ?? null)
    setPages([null])
  }

  return (
    <Card
      title="Scheme tax classes"
      description="Each AMFI scheme's tax class, from its SEBI category and never its name. Hybrids, gold and silver, fund-of-funds, overseas and AMFI's older mixed categories need review; set a class by hand with a reason."
    >
      {schemes.isError && (
        <p role="alert" className={styles.error}>
          {schemes.error.message}
        </p>
      )}
      {schemes.data && (
        <>
          <ul className={styles.counts} aria-label="Schemes per class">
            {schemes.data.counts.map((row) => (
              <li key={row.tax_class}>
                <span>{SCHEME_CLASS_LABELS[row.tax_class]}</span>
                <span className="tabular">{formatQuantity(String(row.count))}</span>
              </li>
            ))}
          </ul>
          {schemes.data.unclassified > 0 && (
            <p className={styles.hint}>
              {formatQuantity(String(schemes.data.unclassified))} schemes have no class yet; the next amfi_nav run
              classifies them.
            </p>
          )}
        </>
      )}
      <div className={styles.form}>
        <label className={styles.field} htmlFor={filterId}>
          <span>Show</span>
          <NativeSelect id={filterId} value={taxClass ?? ''} onChange={(event) => filter(event.target.value)}>
            <option value="">Every class</option>
            {SCHEME_CLASSES.map((key) => (
              <option key={key} value={key}>
                {SCHEME_CLASS_LABELS[key]}
              </option>
            ))}
          </NativeSelect>
        </label>
      </div>
      {schemes.isPending && <LoadingSkeleton shapes={['table']}>Loading the schemes.</LoadingSkeleton>}
      {schemes.data && (
        <DataTable
          caption="Schemes and their tax class"
          columns={columns}
          rows={schemes.data.schemes}
          rowKey={(row) => String(row.amfi_code)}
          stacked
          empty={<p className={styles.hint}>No schemes in this class.</p>}
        />
      )}
      <div className={styles.actions}>
        <Button disabled={pages.length < 2} onClick={() => setPages(pages.slice(0, -1))}>
          Previous
        </Button>
        <Button
          disabled={!schemes.data?.next_after}
          onClick={() => schemes.data?.next_after && setPages([...pages, schemes.data.next_after])}
        >
          Next
        </Button>
      </div>
      <Sheet open={editing !== null} onClose={() => setEditing(null)} title="Set the tax class">
        {editing && <OverrideForm key={editing.amfi_code} scheme={editing} onDone={() => setEditing(null)} />}
      </Sheet>
    </Card>
  )
}

function OverrideForm({ scheme, onDone }: { scheme: SchemeClass; onDone: () => void }) {
  const save = useSetSchemeClass(scheme.amfi_code)
  const clear = useClearSchemeClass(scheme.amfi_code)
  const [taxClass, setTaxClass] = useState<OverrideClass>(
    scheme.override_class && scheme.override_class !== 'needs_review' ? scheme.override_class : 'equity_oriented_fund',
  )
  const [reason, setReason] = useState(scheme.override_reason ?? '')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    save.mutate({ tax_class: taxClass, reason }, { onSuccess: onDone })
  }

  const error = save.error ?? clear.error
  return (
    <form className={styles.sheetForm} onSubmit={submit} aria-label={`Tax class of ${scheme.name}`}>
      <p className={styles.note}>{scheme.name}</p>
      <p className={styles.hint}>
        Category: {scheme.basis || 'none given'}. From the category: {SCHEME_CLASS_LABELS[scheme.derived_class]}.
        {scheme.overridden_at && ` Set by hand ${formatIstDateTime(scheme.overridden_at)}.`}
      </p>
      <label className={styles.field}>
        <span>Tax class</span>
        <NativeSelect
          value={taxClass}
          onChange={(event) => setTaxClass(OVERRIDE_CLASSES.find((key) => key === event.target.value) ?? taxClass)}
        >
          {OVERRIDE_CLASSES.map((key) => (
            <option key={key} value={key}>
              {SCHEME_CLASS_LABELS[key]}
            </option>
          ))}
        </NativeSelect>
      </label>
      <label className={styles.field}>
        <span>Reason</span>
        <Textarea value={reason} maxLength={500} rows={3} onChange={(event) => setReason(event.target.value)} />
      </label>
      <div className={styles.actions}>
        <Button type="submit" variant="primary" disabled={save.isPending}>
          Save class
        </Button>
        {scheme.override_class && (
          <Button disabled={clear.isPending} onClick={() => clear.mutate(undefined, { onSuccess: onDone })}>
            Use the category again
          </Button>
        )}
      </div>
      {error && (
        <p role="alert" className={styles.error}>
          {error.message}
        </p>
      )}
    </form>
  )
}
