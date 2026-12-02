import { History } from 'lucide-react'
import { useId, useState } from 'react'
import { type AuditEntry, useAuditLog } from '../api/system'
import { LoadingSkeleton } from '../components/LoadingSkeleton'
import { NativeSelect } from '../components/ui/native-select'
import { Button } from '../components/Button'
import { Card } from '../components/Card'
import { DataTable, type Column } from '../components/DataTable'
import { EmptyState } from '../components/EmptyState'
import { Sheet } from '../components/Sheet'
import { formatIstDateTime } from '../lib/format'
import styles from './SystemCards.module.css'

type Values = AuditEntry['before']

function words(code: string): string {
  const text = code.replaceAll('_', ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function entity(entry: AuditEntry): string {
  return entry.entity_id === null ? words(entry.entity_type) : `${words(entry.entity_type)} ${entry.entity_id}`
}

function shown(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

export function AuditCard() {
  const [entityType, setEntityType] = useState<string | null>(null)
  const [open, setOpen] = useState<AuditEntry | null>(null)
  const log = useAuditLog(entityType)
  const rows = log.data?.pages.flatMap((page) => page.entries) ?? []
  const types = log.data?.pages[0]?.entity_types ?? []
  const filterId = useId()

  const columns: readonly Column<AuditEntry>[] = [
    { id: 'when', header: 'When', cell: (entry) => formatIstDateTime(entry.occurred_at) },
    {
      id: 'action',
      header: 'Action',
      cell: (entry) => (
        <button type="button" className={styles.linkButton} onClick={() => setOpen(entry)}>
          {words(entry.action)}
        </button>
      ),
    },
    {
      id: 'entity',
      header: 'Changed',
      cell: (entry) => (
        <span className={styles.truncate} title={entity(entry)}>
          {entity(entry)}
        </span>
      ),
    },
    { id: 'actor', header: 'By', cell: (entry) => (entry.actor === 'user' ? 'You' : entry.actor) },
  ]

  return (
    <Card
      title="Audit log"
      description="Imports, manual edits and settings changes, newest first, with the values before and after. Open an entry to compare them."
    >
      <div className={styles.filters}>
        <div className={styles.field}>
          <label htmlFor={filterId}>What changed</label>
          <NativeSelect
            id={filterId}
            value={entityType ?? ''}
            onChange={(event) => setEntityType(event.target.value === '' ? null : event.target.value)}
          >
            <option value="">Everything</option>
            {[...new Set([...types, ...(entityType ? [entityType] : [])])].map((type) => (
              <option key={type} value={type}>
                {words(type)}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      {log.isPending && <LoadingSkeleton shapes={['table']}>Loading the audit log.</LoadingSkeleton>}
      {log.isError && (
        <p role="alert" className={styles.alert}>
          {log.error.message}
        </p>
      )}
      {log.data && (
        <DataTable
          caption="Audit log entries"
          columns={columns}
          rows={rows}
          rowKey={(entry) => String(entry.id)}
          empty={
            <EmptyState compact icon={History} title="Nothing audited yet">
              <p>No import, edit or settings change has been recorded.</p>
            </EmptyState>
          }
        />
      )}
      {log.hasNextPage && (
        <div className={styles.more}>
          <Button onClick={() => void log.fetchNextPage()} disabled={log.isFetchingNextPage}>
            {log.isFetchingNextPage ? 'Loading…' : 'Show older entries'}
          </Button>
          <span className={styles.muted}>{rows.length} shown</span>
        </div>
      )}
      <Sheet open={open !== null} onClose={() => setOpen(null)} title={open ? words(open.action) : 'Audit entry'}>
        {open && <EntryDetail entry={open} />}
      </Sheet>
    </Card>
  )
}

function Cell({ values, field }: { values: Values; field: string }) {
  if (values === null || !(field in values)) return <span className={styles.muted}>Not set</span>
  return <pre>{shown(values[field])}</pre>
}

function EntryDetail({ entry }: { entry: AuditEntry }) {
  const fields = [...new Set([...Object.keys(entry.before ?? {}), ...Object.keys(entry.after ?? {})])]
  return (
    <>
      <dl className={styles.details}>
        <div>
          <dt>When</dt>
          <dd>{formatIstDateTime(entry.occurred_at)}</dd>
        </div>
        <div>
          <dt>Changed</dt>
          <dd>{entity(entry)}</dd>
        </div>
        <div>
          <dt>By</dt>
          <dd>{entry.actor === 'user' ? 'You, in the app' : entry.actor}</dd>
        </div>
      </dl>
      <div className={styles.section}>
        <h3 className={styles.sectionTitle}>Before and after</h3>
        {entry.before === null && <p className={styles.muted}>Nothing was there before.</p>}
        {entry.after === null && <p className={styles.muted}>It was removed.</p>}
        <table className={styles.compare}>
          <caption className="sr-only">Values before and after</caption>
          <thead>
            <tr>
              <th scope="col">Field</th>
              <th scope="col">Before</th>
              <th scope="col">After</th>
            </tr>
          </thead>
          <tbody>
            {fields.map((field) => {
              const changed = shown(entry.before?.[field]) !== shown(entry.after?.[field])
              return (
                <tr key={field} className={changed ? styles.changed : undefined}>
                  <th scope="row">
                    <span className={styles.stack}>
                      {field}
                      {changed && <span className={styles.muted}>Changed</span>}
                    </span>
                  </th>
                  <td>
                    <Cell values={entry.before} field={field} />
                  </td>
                  <td>
                    <Cell values={entry.after} field={field} />
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}
