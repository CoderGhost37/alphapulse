import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { BarList } from './BarList'

describe('BarList', () => {
  it('fills each bar as much of the track as its percent, the track standing for 100%', () => {
    render(
      <BarList
        label="Largest holdings"
        items={[
          { key: 'a', label: 'Vindhya', percent: '46.5' },
          { key: 'b', label: 'Asha', percent: '2.7' },
        ]}
      />,
    )
    const rows = within(screen.getByRole('list', { name: 'Largest holdings' })).getAllByRole('listitem')
    const fills = rows.map((row) => row.querySelectorAll('rect')[1]?.getAttribute('width'))
    expect(fills).toEqual(['46.5%', '2.7%'])
    expect(rows[0]).toHaveTextContent('Vindhya46.5%')
  })
})
