import { Link } from 'react-router'
import { useExitLoads, type ExitLoad } from '../api/exitLoads'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { formatIstDate } from '../lib/format'
import ledger from './Ledger.module.css'
import styles from './Settings.module.css'

const PLAN_LABELS = { direct: 'Direct plan', regular: 'Regular plan' } as const

const COLUMNS: readonly Column<ExitLoad>[] = [
  {
    id: 'scheme',
    header: 'Scheme',
    cell: (row) => (
      <span className={ledger.stack}>
        <Link to={`/funds/${row.amfi_code}`} className={ledger.link}>
          {row.name}
        </Link>
        <span className={styles.hint}>
          {[row.plan && PLAN_LABELS[row.plan], row.option, `AMFI code ${row.amfi_code}`].filter(Boolean).join('. ')}.
        </span>
      </span>
    ),
  },
  {
    id: 'load',
    header: 'Exit load',
    cell: (row) => (
      <span className={ledger.stack}>
        {row.schedule?.summary}
        {row.schedule?.note && <span className={styles.hint}>Note, not computed: {row.schedule.note}</span>}
      </span>
    ),
  },
  {
    id: 'checked',
    header: 'Checked',
    cell: (row) =>
      row.schedule && (
        <span className={ledger.stack}>
          {formatIstDate(row.schedule.checked_on)}
          <a href={row.schedule.document_url} className={ledger.link} target="_blank" rel="noreferrer noopener">
            Scheme document
          </a>
        </span>
      ),
  },
]

/** Every exit load entered. Each is entered and changed on its scheme's sheet in Funds. */
export function ExitLoadsCard() {
  const loads = useExitLoads()
  return (
    <Card
      title="Exit loads"
      description="Typed in from each scheme's document; AMFI's files carry none, so a scheme not listed has none entered. Enter or change one from the scheme's sheet in Funds. The sell preview charges it on each lot by its own allotment date."
    >
      {loads.isPending && <LoadingSkeleton shapes={['table']}>Loading the exit loads.</LoadingSkeleton>}
      {loads.isError && (
        <p role="alert" className={styles.error}>
          {loads.error.message}
        </p>
      )}
      {loads.data && (
        <DataTable
          caption="Exit loads entered"
          columns={COLUMNS}
          rows={loads.data}
          rowKey={(row) => String(row.amfi_code)}
          stacked
          empty={
            <p className={styles.hint}>
              No exit load is entered yet. Open a scheme in <Link to="/funds" className={ledger.link}>Funds</Link> and enter it from its
              scheme document.
            </p>
          }
        />
      )}
    </Card>
  )
}
