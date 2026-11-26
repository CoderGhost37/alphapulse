import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { DataTable, type Column } from './DataTable'

interface Row {
  id: string
  name: string
}

const columns: Column<Row>[] = [{ id: 'name', header: 'Name', cell: (row) => row.name, sortable: true }]
const rows = [{ id: 'one', name: 'Report one' }]

describe('DataTable', () => {
  it.each([false, true])('preserves its named region, caption and sorting when stacked is %s', async (stacked) => {
    const user = userEvent.setup()
    const onSort = vi.fn()
    render(<DataTable caption="Research reports" columns={columns} rows={rows} rowKey={(row) => row.id} stacked={stacked} sort={{ by: 'name', descending: false, onSort }} />)
    const region = screen.getByRole('region', { name: 'Research reports' })
    expect(region).toHaveAttribute('tabindex', '0')
    const table = within(region).getByRole('table', { name: 'Research reports' })
    expect(within(table).getByRole('cell', { name: 'Report one' })).toBeInTheDocument()
    expect(within(table).getByRole('columnheader')).toHaveAttribute('aria-sort', 'ascending')
    await user.click(within(table).getByRole('button', { name: 'Name' }))
    expect(onSort).toHaveBeenCalledWith('name')
  })

  it('is named by a visible heading when one is given, with no hidden caption', () => {
    render(
      <>
        <h3 id="reports-heading">Reports this year</h3>
        <DataTable caption="Research reports" labelledBy="reports-heading" columns={columns} rows={rows} rowKey={(row) => row.id} stacked />
      </>,
    )
    const region = screen.getByRole('region', { name: 'Reports this year' })
    const table = within(region).getByRole('table', { name: 'Reports this year' })
    expect(table.querySelector('caption')).toBeNull()
  })
})
