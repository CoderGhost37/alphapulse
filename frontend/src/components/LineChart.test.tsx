import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LineChart } from './LineChart'

const POINTS = [
  { label: '2023', value: '9.19' },
  { label: '2024', value: '6.5' },
  { label: '2025', value: '7.56666179284244' },
]

const QUARTERS = Array.from({ length: 17 }, (_, index) => ({
  label: `Q${(index % 4) + 1} FY ${2022 + Math.floor(index / 4)}-${23 + Math.floor(index / 4)}`,
  value: String(5_500_000 + index * 150_000),
}))

let resize: ((width: number) => void) | undefined

class FakeResizeObserver {
  private readonly callback: ResizeObserverCallback
  constructor(callback: ResizeObserverCallback) {
    this.callback = callback
  }
  observe() {
    resize = (width) =>
      this.callback([{ contentRect: { width } } as ResizeObserverEntry], this as unknown as ResizeObserver)
  }
  disconnect() {}
}

/** Draws the chart at `width` CSS pixels, as a card of that width would. */
function renderAt(width: number, tone?: 'series' | 'price') {
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
  const view = render(<LineChart summary="Real GVA" points={QUARTERS} unit="₹ crore" tone={tone} />)
  act(() => resize?.(width))
  const chart = screen.getByRole('img', { name: 'Real GVA' })
  vi.spyOn(chart, 'getBoundingClientRect').mockReturnValue({ left: 0, width } as DOMRect)
  return { ...view, chart }
}

function xLabels(chart: Element): string[] {
  const periods = new Set(QUARTERS.map((point) => point.label))
  return [...chart.querySelectorAll('text')].map((text) => text.textContent ?? '').filter((text) => periods.has(text))
}

afterEach(() => {
  resize = undefined
})

describe('LineChart', () => {
  it('names the series for screen readers and labels the latest value', () => {
    render(<LineChart summary="Real GDP growth, IND, 2023 to 2025" points={POINTS} unit="% a year" />)

    expect(screen.getByRole('img', { name: 'Real GDP growth, IND, 2023 to 2025' })).toBeInTheDocument()
    expect(screen.getByText('7.57')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Tap the chart to read a value')
  })

  it('shows the end label and the readout through a formatter when given one', async () => {
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    render(
      <LineChart
        summary="Book"
        points={[
          { label: 'Oct 2026', value: '150000.00' },
          { label: 'Nov 2026', value: '196316.00' },
        ]}
        unit="₹"
        name="Index"
        compare={{ name: 'Put in', values: ['140000.00', '75830.00'] }}
        mark={{ name: 'Yours', value: '200100.00' }}
        format={(value) => `₹${value.split('.')[0]}`}
      />,
    )
    const chart = screen.getByRole('img', { name: 'Book' })
    expect(within(chart as unknown as HTMLElement).getByText('₹196316')).toBeInTheDocument()
    chart.focus()
    await userEvent.keyboard('{End}')
    const readout = screen.getByRole('status')
    expect(readout).toHaveTextContent('₹196316')
    expect(readout).toHaveTextContent('₹75830 Put in')
    expect(readout).toHaveTextContent('₹200100 Yours')
    expect(readout).not.toHaveTextContent('196316.00')
  })

  it('keeps the Overview index chart’s last date label inside its card at 320 px', () => {
    // A 320 px page less two 16 px gutters and the card's two 20 px sides of padding.
    const width = 320 - 2 * 16 - 2 * 20
    // Seven month ends, so the axis draws every third label and the last is the latest month's.
    const months = ['May 2026', 'Jun 2026', 'Jul 2026', 'Aug 2026', 'Sep 2026', 'Oct 2026', 'Nov 2026']
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    render(
      <LineChart
        summary="Index"
        points={months.map((label, at) => ({ label, value: String(100000 + at * 5000) }))}
        unit="₹"
        name="Nifty 50, no dividends"
        compare={{ name: 'Put in, net', values: months.map(() => '100000') }}
        height={104}
      />,
    )
    act(() => resize?.(width))
    const chart = screen.getByRole('img', { name: 'Index' })
    // The period labels along the bottom, not the end tag, which is centred too.
    const labels = [...chart.querySelectorAll('text[text-anchor="middle"]')].filter((text) => text.getAttribute('y') === String(104 - 8))
    const last = labels[labels.length - 1]!
    expect(last.textContent).toBe('Nov 2026')
    // The axis font's width per character, as the chart lays its labels out.
    const right = Number(last.getAttribute('x')) + (last.textContent!.length * 6.7) / 2
    expect(right).toBeLessThanOrEqual(width + 20)
  })

  it('reads values point by point from the keyboard, exact value first', async () => {
    const user = userEvent.setup()
    render(<LineChart summary="Real GDP growth" points={POINTS} unit="% a year" />)

    await user.tab()
    expect(screen.getByRole('status')).toHaveTextContent('7.566661792842442025 · % a year')

    await user.keyboard('{ArrowLeft}')
    expect(screen.getByRole('status')).toHaveTextContent('6.52024 · % a year')

    await user.keyboard('{Home}')
    expect(screen.getByRole('status')).toHaveTextContent('9.192023')

    await user.tab()
    expect(screen.getByRole('status')).toHaveTextContent('Tap the chart to read a value')
  })

  it('reads a price as its change since the first point, signed in rupees and percent', async () => {
    const user = userEvent.setup()
    render(<LineChart summary="NAV" points={POINTS} unit="NAV (₹)" tone="price" />)

    await user.tab()
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('7.56666179284244')
    expect(status).toHaveTextContent('Down ▼−₹1.62 (Down ▼−17.66%)')

    await user.keyboard('{Home}')
    expect(screen.getByRole('status')).toHaveTextContent('Unchanged ₹0.00 (Unchanged 0.00%)')
  })

  it('shows a price change on hover and none for a plain series', () => {
    const { chart, unmount } = renderAt(400, 'price')
    fireEvent.pointerMove(chart, { pointerType: 'mouse', clientX: 399 })
    expect(screen.getByRole('status')).toHaveTextContent('Up ▲+₹24,00,000.00 (Up ▲+43.64%)')
    unmount()

    const { chart: plain } = renderAt(400)
    fireEvent.pointerMove(plain, { pointerType: 'mouse', clientX: 399 })
    expect(screen.getByRole('status')).toHaveTextContent('7900000Q1 FY 2026-27 · ₹ crore')
    expect(screen.getByRole('status')).not.toHaveTextContent('₹24')
  })

  it('draws at the measured width and shows fewer period labels on a narrow card', () => {
    const { chart, unmount } = renderAt(900)
    expect(chart).toHaveAttribute('width', '900')
    const wide = xLabels(chart)
    unmount()

    const narrow = xLabels(renderAt(246).chart)
    expect(narrow.length).toBeGreaterThanOrEqual(2)
    expect(narrow.length).toBeLessThan(wide.length)
    expect(narrow[0]).toBe('Q1 FY 2022-23')
  })

  it('keeps a tapped point after the finger lifts and leaves, until a tap outside', () => {
    const { chart } = renderAt(400)

    fireEvent.pointerDown(chart, { pointerType: 'touch', clientX: 120 })
    fireEvent.pointerUp(chart, { pointerType: 'touch', clientX: 120 })
    fireEvent.pointerLeave(chart, { pointerType: 'touch' })
    const tapped = screen.getByRole('status').textContent
    expect(tapped).toMatch(/Q\d FY .* · ₹ crore/)
    expect(tapped).not.toContain('Q1 FY 2026-27')

    fireEvent.pointerDown(chart, { pointerType: 'touch', clientX: 399 })
    expect(screen.getByRole('status')).toHaveTextContent('7900000')
    expect(screen.getByRole('status')).toHaveTextContent('Q1 FY 2026-27')

    fireEvent.pointerDown(document.body)
    expect(screen.getByRole('status')).toHaveTextContent('Tap the chart to read a value')
  })

  it('previews a mouse hover only while the pointer is over the chart', () => {
    const { chart } = renderAt(400)

    fireEvent.pointerMove(chart, { pointerType: 'mouse', clientX: 399 })
    expect(screen.getByRole('status')).toHaveTextContent('Q1 FY 2026-27')

    fireEvent.pointerLeave(chart, { pointerType: 'mouse' })
    expect(screen.getByRole('status')).toHaveTextContent('Tap the chart to read a value')
  })

  it('keeps the readout in the same reserved box before and after a selection', () => {
    const { chart } = renderAt(320)
    const before = screen.getByRole('status')
    const reserved = before.className

    fireEvent.pointerDown(chart, { pointerType: 'touch', clientX: 200 })

    const after = screen.getByRole('status')
    expect(after).toBe(before)
    expect(after.className).toBe(reserved)
    expect(after).not.toHaveTextContent('Tap the chart to read a value')
  })
})
