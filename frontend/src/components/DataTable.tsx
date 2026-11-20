import type { ReactNode } from 'react'
import styles from './DataTable.module.css'

export interface Column<Row> {
  id: string
  header: string
  cell: (row: Row) => ReactNode
  /** Right-aligned, monospace, tabular figures. */
  numeric?: boolean
  /** The header sorts the table when the table is given `sort`. */
  sortable?: boolean
}

export interface TableSort {
  by: string
  descending: boolean
  /** Asked to sort by a column; the caller orders the rows. */
  onSort: (columnId: string) => void
}

interface DataTableProps<Row> {
  /** Names the table for screen readers. It is not drawn. */
  caption: string
  columns: readonly Column<Row>[]
  rows: readonly Row[]
  rowKey: (row: Row) => string
  /** Shown instead of the table when there are no rows. */
  empty?: ReactNode
  /**
   * Below 900px, draw each row as a block with its cells one under another, instead of a table
   * that scrolls sideways. Each cell must then read on its own, since the headers are hidden.
   */
  stacked?: boolean
  sort?: TableSort
}

export function DataTable<Row>({ caption, columns, rows, rowKey, empty, stacked = false, sort }: DataTableProps<Row>) {
  if (rows.length === 0 && empty) return <>{empty}</>
  // Changing a table's display drops its table semantics in some browsers, so stacked tables
  // restate them as roles.
  const role = (name: string) => (stacked ? name : undefined)
  return (
    <div
      className={stacked ? `${styles.scroll} ${styles.stacked}` : styles.scroll}
      role="region"
      aria-label={caption}
      tabIndex={0}
    >
      <table className={styles.table} role={role('table')}>
        <caption className="sr-only">{caption}</caption>
        <thead role={role('rowgroup')}>
          <tr role={role('row')}>
            {columns.map((column) => (
              <th
                key={column.id}
                scope="col"
                role={role('columnheader')}
                className={column.numeric ? styles.numeric : undefined}
                aria-sort={
                  sort?.by === column.id ? (sort.descending ? 'descending' : 'ascending') : undefined
                }
              >
                {sort && column.sortable ? (
                  <button type="button" className={styles.sort} onClick={() => sort.onSort(column.id)}>
                    {column.header}
                    <span aria-hidden className={styles.arrow}>
                      {sort.by === column.id ? (sort.descending ? '↓' : '↑') : ''}
                    </span>
                  </button>
                ) : (
                  column.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody role={role('rowgroup')}>
          {rows.map((row) => (
            <tr key={rowKey(row)} role={role('row')}>
              {columns.map((column) => (
                <td
                  key={column.id}
                  role={role('cell')}
                  className={column.numeric ? `${styles.numeric} tabular` : undefined}
                >
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
