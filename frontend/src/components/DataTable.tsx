import type { ReactNode } from 'react'
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from './ui/table'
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
  /**
   * The id of a visible heading that names the table. The table and its scroll region are then
   * named by it, and no hidden caption repeats it. Without it, `caption` names them.
   */
  labelledBy?: string
}

export function DataTable<Row>({ caption, columns, rows, rowKey, empty, stacked = false, sort, labelledBy }: DataTableProps<Row>) {
  if (rows.length === 0 && empty) return <>{empty}</>
  // Changing a table's display drops its table semantics in some browsers, so stacked tables
  // restate them as roles.
  const role = (name: string) => (stacked ? name : undefined)
  return (
    <Table
      role={role('table')}
      aria-labelledby={labelledBy}
      containerProps={{
        className: stacked ? styles.stacked : undefined,
        role: 'region',
        'aria-label': labelledBy ? undefined : caption,
        'aria-labelledby': labelledBy,
        tabIndex: 0,
      }}
    >
      {!labelledBy && <TableCaption className="sr-only">{caption}</TableCaption>}
      <TableHeader role={role('rowgroup')}>
        <TableRow role={role('row')}>
          {columns.map((column) => (
            <TableHead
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
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody role={role('rowgroup')}>
        {rows.map((row) => (
          <TableRow key={rowKey(row)} role={role('row')}>
            {columns.map((column) => (
              <TableCell
                key={column.id}
                role={role('cell')}
                className={column.numeric ? `${styles.numeric} tabular` : undefined}
              >
                {column.cell(row)}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
