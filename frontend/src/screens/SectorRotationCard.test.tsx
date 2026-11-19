import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ResearchRun, SectorScore, SectorStage } from '../api/sectors'
import { SectorRotationCard } from './SectorRotationCard'
import styles from './SectorRotationCard.module.css'

interface Staged {
  stage: SectorStage
  trend: string
  before: string
  momentum: string
  weeksAbove: number
  early?: boolean
}

function sector(code: string, name: string, staged: Staged | { detail: string }): SectorScore {
  const stage =
    'detail' in staged
      ? {
          value: null,
          detail: staged.detail,
          week: '2026-11-20',
          rs_trend: null,
          rs_trend_before: null,
          rs_momentum: null,
          weeks_above: null,
        }
      : {
          value: staged.stage,
          detail: null,
          week: '2026-11-20',
          rs_trend: staged.trend,
          rs_trend_before: staged.before,
          rs_momentum: staged.momentum,
          weeks_above: staged.weeksAbove,
        }
  return {
    sector_code: code,
    sector_name: name,
    composite: '0.1000',
    weight_used: '1.00',
    factors_used: 1,
    partial: false,
    previous_composite: null,
    composite_change: null,
    trend_1m: { value: null, detail: 'No run a month before.' },
    trend_3m: { value: null, detail: 'No run three months before.' },
    stage,
    early: !('detail' in staged) && (staged.early ?? false),
    values: [],
  }
}

const SECTORS = [
  sector('capital_goods', 'Capital goods', {
    stage: 'just_started',
    trend: '1.0653',
    before: '1.0360',
    momentum: '0.0293',
    weeksAbove: 8,
    early: true,
  }),
  sector('banks', 'Banks', { stage: 'underway', trend: '1.0400', before: '1.0350', momentum: '0.0050', weeksAbove: 15 }),
  sector('fmcg', 'FMCG', { stage: 'fading', trend: '1.0200', before: '1.0300', momentum: '-0.0100', weeksAbove: 1 }),
  sector('it', 'Information technology', {
    stage: 'starting',
    trend: '0.9500',
    before: '0.9380',
    momentum: '0.0120',
    weeksAbove: 0,
  }),
  sector('metals_mining', 'Metals and mining', {
    stage: 'not_started',
    trend: '0.9700',
    before: '0.9900',
    momentum: '-0.0200',
    weeksAbove: 0,
  }),
  sector('forest_materials', 'Forest materials', { detail: 'Forest materials has no member with a close.' }),
  sector('insurance', 'Insurance', { detail: 'Only 12 weekly RS values end on 20 Nov 2026, and a stage needs 30.' }),
  sector('textiles', 'Textiles', { detail: 'Only 12 weekly RS values end on 20 Nov 2026, and a stage needs 30.' }),
]

function researchRun(sectors: SectorScore[] = SECTORS): ResearchRun {
  return {
    run: {
      id: 3,
      taken_at: '2026-11-20T03:43:00+05:30',
      by_schedule: false,
      method: 'sector-z/1',
      factors_total: 7,
      factors_built: 5,
      factors_scored: 5,
      factors_weighted: 5,
      sectors_partial: 0,
    },
    against: null,
    weights_changed: false,
    trend_base_1m: { months: 1, run: null, detail: 'No run a month before.' },
    trend_base_3m: { months: 3, run: null, detail: 'No run three months before.' },
    factors: [],
    sectors,
    allocation: {
      settings: {
        mode: 'concentrated',
        top_n: 6,
        lambda: '0.50',
        sector_cap: 30,
        tilt_low: '0.5',
        tilt_high: '2',
      },
      rows: [],
      unallocated: '100.00',
      detail: null,
    },
  }
}

function chart() {
  return within(screen.getByRole('group', { name: 'Sector rotation, week to 20 Nov 2026' }))
}

describe('Rotation card', () => {
  it('draws one point per staged sector, named by its stage', () => {
    render(<SectorRotationCard run={researchRun()} />)

    const points = chart().getAllByRole('radio')
    expect(points.map((point) => point.getAttribute('aria-label'))).toEqual([
      'Information technology, Starting',
      'Metals and mining, Not started',
      'FMCG, Fading',
      'Banks, Underway',
      'Capital goods, Just started, early',
    ])
    expect(chart().queryByRole('radio', { name: /Forest materials|Insurance|Textiles/ })).not.toBeInTheDocument()
  })

  it('labels the four quadrants in the plan’s words', () => {
    render(<SectorRotationCard run={researchRun()} />)

    for (const quadrant of ['Starting', 'Just started or underway', 'Fading', 'Not started']) {
      expect(chart().getByText(quadrant)).toBeInTheDocument()
    }
  })

  it('rings only the early sector', () => {
    render(<SectorRotationCard run={researchRun()} />)

    const early = chart().getByRole('radio', { name: 'Capital goods, Just started, early' })
    expect(early.querySelector(`.${styles.ring}`)).not.toBeNull()
    const others = chart().getAllByRole('radio').filter((point) => point !== early)
    expect(others.every((point) => point.querySelector(`.${styles.ring}`) === null)).toBe(true)
  })

  it('reads a clicked point out and keeps it after the pointer leaves', async () => {
    const user = userEvent.setup()
    render(<SectorRotationCard run={researchRun()} />)

    expect(screen.getByRole('status')).toHaveTextContent('Select a point')
    const point = chart().getByRole('radio', { name: /Capital goods/ })
    await user.click(point)
    await user.unhover(point)

    const readout = within(screen.getByRole('status'))
    expect(readout.getByText('Capital goods')).toBeInTheDocument()
    expect(readout.getByText('Just started')).toBeInTheDocument()
    expect(readout.getByText('1.0653')).toBeInTheDocument()
    expect(readout.getByText('+0.0293')).toBeInTheDocument()
    expect(readout.getByText('8 weeks')).toBeInTheDocument()
    expect(readout.getByText('Yes')).toBeInTheDocument()
    expect(point).toHaveAttribute('aria-checked', 'true')
  })

  it('reads points from the keyboard, left to right', async () => {
    const user = userEvent.setup()
    render(<SectorRotationCard run={researchRun()} />)

    await user.tab()
    expect(chart().getByRole('radio', { name: 'Information technology, Starting' })).toHaveFocus()
    expect(screen.getByRole('status')).toHaveTextContent('Information technologyStarting')
    expect(screen.getByRole('status')).toHaveTextContent('0.9500')

    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('status')).toHaveTextContent('Metals and miningNot started')
    expect(screen.getByRole('status')).toHaveTextContent('−0.0200')

    await user.keyboard('{End}')
    expect(chart().getByRole('radio', { name: /Capital goods/ })).toHaveFocus()
    expect(screen.getByRole('status')).toHaveTextContent('Capital goodsJust started')

    await user.tab()
    expect(screen.getByRole('status')).toHaveTextContent('Capital goodsJust started')
  })

  it('lists every point in a table for screen readers', () => {
    render(<SectorRotationCard run={researchRun()} />)

    const table = within(
      screen.getByRole('table', { name: 'Sector rotation: RS trend and RS momentum by sector' }),
    )
    const rows = table.getAllByRole('row').slice(1)
    expect(rows.map((row) => row.textContent)).toEqual([
      'Information technologyStarting0.9500+0.0120',
      'Metals and miningNot started0.9700−0.0200',
      'FMCGFading1.0200−0.0100',
      'BanksUnderway1.0400+0.0050',
      'Capital goodsJust started, early1.0653+0.0293',
    ])
  })

  it('lists the sectors without a stage with their reasons', () => {
    render(<SectorRotationCard run={researchRun()} />)

    const items = within(screen.getByRole('list', { name: 'No stage' })).getAllByRole('listitem')
    expect(items.map((item) => item.textContent)).toEqual([
      'Forest materials: Forest materials has no member with a close.',
      'Insurance, Textiles: Only 12 weekly RS values end on 20 Nov 2026, and a stage needs 30.',
    ])
  })

  it('draws nothing when no sector in the run has a stage', () => {
    const before = 'This run was taken before stages were built.'
    render(<SectorRotationCard run={researchRun([sector('banks', 'Banks', { detail: before })])} />)

    expect(screen.queryByRole('group')).not.toBeInTheDocument()
    expect(screen.getByText('No sector has a stage in this run.')).toBeInTheDocument()
    expect(screen.getByText(new RegExp(before))).toBeInTheDocument()
  })

  it('asks for a run when there is none', () => {
    render(<SectorRotationCard run={undefined} />)

    expect(screen.getByText('No run yet. Take one in Sector scores to see the rotation.')).toBeInTheDocument()
  })
})
