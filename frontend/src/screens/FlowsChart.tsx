import { useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { FlowDay } from '../api/market'
import { Change } from '../components/Change'
import { formatCrore, formatIstDate } from '../lib/format'
import { niceTicks } from '../lib/ticks'
import { useWidth } from '../lib/useWidth'
import styles from './MarketStrip.module.css'

const DEFAULT_WIDTH = 720
const AXIS_CHAR = 6.7
const TITLE_BAND = 22
const PANEL_GAP = 34
const AXIS_BAND = 24
const END_LABEL = 34
const MAX_BAR = 10
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const SERIES = ['fii', 'dii'] as const
type Series = (typeof SERIES)[number]
const LABELS: Record<Series, string> = { fii: 'FII', dii: 'DII' }

/** Geometry only: amounts are drawn from numbers but always shown from the API's strings. */
function amount(value: string | null | undefined): number | null {
  return value == null ? null : Number(value)
}

function net(day: FlowDay, series: Series): number | null {
  return amount(day[series]?.net)
}

function sum(day: FlowDay, series: Series): number | null {
  return amount(series === 'fii' ? day.fii_sum_20 : day.dii_sum_20)
}

function tickText(value: number): string {
  return value.toLocaleString('en-IN', { maximumFractionDigits: 0 })
}

function axis(values: readonly number[]) {
  const ticks = niceTicks(Math.min(0, ...values), Math.max(0, ...values))
  return { ticks, low: ticks[0]!, high: ticks[ticks.length - 1]! }
}

function present(values: readonly (number | null)[]): number[] {
  return values.filter((value): value is number => value !== null)
}

function monthTicks(days: readonly FlowDay[], slot: number) {
  const every = Math.max(1, Math.ceil((3 * AXIS_CHAR + 14) / (slot * 21)))
  let seen = 0
  return days.flatMap((day, index) => {
    const previous = days[index - 1]
    if (index === 0 || previous?.day.slice(0, 7) === day.day.slice(0, 7)) return []
    seen += 1
    return seen % every === 0 ? [{ index, label: MONTHS[Number(day.day.slice(5, 7)) - 1]! }] : []
  })
}

function layout(days: readonly FlowDay[], width: number) {
  const bars = axis(present(days.flatMap((day) => SERIES.map((series) => net(day, series)))))
  const lines = axis(present(days.flatMap((day) => SERIES.map((series) => sum(day, series)))))
  const labels = [...bars.ticks, ...lines.ticks].map(tickText)
  const left = Math.max(40, ...labels.map((label) => label.length * AXIS_CHAR + 10))
  const right = width - END_LABEL
  const plotWidth = right - left
  const panel = Math.round(Math.min(170, Math.max(110, width * 0.22)))
  const lineTop = TITLE_BAND
  const lineBottom = lineTop + panel
  const barTop = lineBottom + PANEL_GAP
  const barBottom = barTop + panel
  const slot = plotWidth / Math.max(1, days.length)
  // Two bars a day, with a 2px gap between days once there is room for one.
  const gap = slot >= 6 ? 2 : 0
  const barWidth = Math.max(1, Math.min(MAX_BAR, (slot - gap) / 2))
  const xLeft = (index: number) => left + index * slot
  const x = (index: number) => xLeft(index) + slot / 2
  const yLine = (value: number) => lineBottom - ((value - lines.low) / (lines.high - lines.low)) * panel
  const yBar = (value: number) => barBottom - ((value - bars.low) / (bars.high - bars.low)) * panel
  const paths = Object.fromEntries(
    SERIES.map((series) => {
      let drawing = false
      const path = days
        .map((day, index) => {
          const value = sum(day, series)
          if (value === null) {
            drawing = false
            return ''
          }
          const step = `${drawing ? 'L' : 'M'}${x(index).toFixed(1)},${yLine(value).toFixed(1)}`
          drawing = true
          return step
        })
        .join('')
      return [series, path]
    }),
  ) as Record<Series, string>
  return {
    width,
    height: barBottom + AXIS_BAND,
    left,
    right,
    slot,
    barWidth,
    lineTop,
    lineBottom,
    barTop,
    barBottom,
    x,
    xLeft,
    yLine,
    yBar,
    bars,
    lines,
    paths,
    months: monthTicks(days, slot),
  }
}

function summaryText(days: readonly FlowDay[]): string {
  const first = days[0]
  const last = days[days.length - 1]
  if (!first || !last) return 'No FII or DII figures are stored yet.'
  const latest = (series: Series) => {
    const figure = last[series]
    const total = series === 'fii' ? last.fii_sum_20 : last.dii_sum_20
    const sumText = total === null ? 'no 20-session sum yet' : `20-session sum ${formatCrore(total, { signed: true })}`
    return `${LABELS[series]} net ${figure ? formatCrore(figure.net, { signed: true }) : 'not stored'}, ${sumText}`
  }
  return `FII and DII daily net buying in the NSE cash market, in rupees crore, from ${formatIstDate(first.day)} to ${formatIstDate(last.day)}, ${days.length} sessions. On ${formatIstDate(last.day)}: ${latest('fii')}; ${latest('dii')}.`
}

interface FlowsChartProps {
  /** Oldest first. */
  days: readonly FlowDay[]
}

export function FlowsChart({ days }: FlowsChartProps) {
  const readoutId = useId()
  const frameRef = useRef<HTMLDivElement>(null)
  const svgRef = useRef<SVGSVGElement>(null)
  const width = useWidth(frameRef, DEFAULT_WIDTH)
  // A tap, a click or the keyboard pins a day until another is chosen; a mouse hover only previews.
  const [selected, setSelected] = useState<number | null>(null)
  const [hovered, setHovered] = useState<number | null>(null)
  const geometry = useMemo(() => layout(days, width), [days, width])

  const last = days.length - 1
  const shownAt = hovered ?? selected
  const shown = shownAt === null ? null : Math.min(last, shownAt)

  function nearest(event: PointerEvent<SVGSVGElement>): number | null {
    const box = svgRef.current?.getBoundingClientRect()
    if (!box || box.width === 0 || days.length === 0) return null
    const plotX = ((event.clientX - box.left) / box.width) * geometry.width - geometry.left
    return Math.min(last, Math.max(0, Math.floor(plotX / geometry.slot)))
  }

  function step(event: KeyboardEvent<SVGSVGElement>) {
    const moves: Record<string, (from: number) => number> = {
      ArrowLeft: (from) => from - 1,
      ArrowRight: (from) => from + 1,
      PageUp: (from) => from - 20,
      PageDown: (from) => from + 20,
      Home: () => 0,
      End: () => last,
    }
    const move = moves[event.key]
    if (!move) return
    event.preventDefault()
    setSelected(Math.min(last, Math.max(0, move(selected ?? last))))
  }

  if (days.length === 0) return <p className={styles.hint}>No FII or DII figures are stored yet.</p>

  const { left, right, lineTop, lineBottom, barTop, barBottom, x, xLeft, yLine, yBar, bars, lines } = geometry
  const ends = SERIES.flatMap((series) => {
    const value = sum(days[last]!, series)
    return value === null ? [] : [{ series, y: yLine(value) }]
  })
  // Keep the two end labels apart when the lines end close together.
  if (ends.length === 2 && Math.abs(ends[0]!.y - ends[1]!.y) < 14) {
    const [upper, lower] = ends[0]!.y <= ends[1]!.y ? [ends[0]!, ends[1]!] : [ends[1]!, ends[0]!]
    const middle = (upper.y + lower.y) / 2
    upper.y = middle - 7
    lower.y = middle + 7
  }

  return (
    <figure className={styles.figure}>
      <ul className={styles.legend} aria-label="Key">
        {SERIES.map((series) => (
          <li key={series}>
            <span className={styles.swatch} data-series={series} aria-hidden />
            {LABELS[series]}
          </li>
        ))}
        <li className={styles.legendNote}>Lines: 20-session sum. Bars: each session's net.</li>
      </ul>
      <div ref={frameRef} className={styles.frame}>
        <svg
          ref={svgRef}
          className={styles.svg}
          width={geometry.width}
          height={geometry.height}
          viewBox={`0 0 ${geometry.width} ${geometry.height}`}
          role="img"
          aria-label={summaryText(days)}
          aria-describedby={shown !== null ? readoutId : undefined}
          tabIndex={0}
          onKeyDown={step}
          onFocus={() => setSelected((current) => current ?? last)}
          onBlur={() => setSelected(null)}
          onPointerDown={(event) => setSelected(nearest(event))}
          onPointerMove={(event) => {
            if (event.pointerType === 'mouse') setHovered(nearest(event))
            else if (event.buttons !== 0) setSelected(nearest(event))
          }}
          onPointerLeave={() => setHovered(null)}
        >
          <g aria-hidden>
            <text className={styles.panelTitle} x={left} y={14}>
              20-session sum, ₹ crore
            </text>
            <text className={styles.panelTitle} x={left} y={barTop - 10}>
              Net each session, ₹ crore
            </text>
            {geometry.months.map(({ index, label }) => (
              <g key={index}>
                <line className={styles.grid} x1={xLeft(index)} x2={xLeft(index)} y1={lineTop} y2={lineBottom} />
                <line className={styles.grid} x1={xLeft(index)} x2={xLeft(index)} y1={barTop} y2={barBottom} />
                <text className={styles.tick} x={xLeft(index)} y={barBottom + 16} textAnchor="middle">
                  {label}
                </text>
              </g>
            ))}
            {lines.ticks.map((tick) => (
              <g key={`line${tick}`}>
                <line className={tick === 0 ? styles.zero : styles.grid} x1={left} x2={right} y1={yLine(tick)} y2={yLine(tick)} />
                <text className={styles.tick} x={left - 8} y={yLine(tick)} textAnchor="end" dominantBaseline="middle">
                  {tickText(tick)}
                </text>
              </g>
            ))}
            {bars.ticks.map((tick) => (
              <g key={`bar${tick}`}>
                <line className={styles.grid} x1={left} x2={right} y1={yBar(tick)} y2={yBar(tick)} />
                <text className={styles.tick} x={left - 8} y={yBar(tick)} textAnchor="end" dominantBaseline="middle">
                  {tickText(tick)}
                </text>
              </g>
            ))}
            <g className={styles.bars} data-active={shown !== null ? 'true' : undefined}>
              {days.flatMap((day, index) =>
                SERIES.flatMap((series, at) => {
                  const value = net(day, series)
                  if (value === null) return []
                  const top = yBar(Math.max(0, value))
                  const bottom = yBar(Math.min(0, value))
                  // A 1px surface gap between a day's two bars once they are wide enough.
                  const inset = geometry.barWidth > 3 ? 1 : 0
                  const start = x(index) - geometry.barWidth + at * (geometry.barWidth + inset)
                  return [
                    <rect
                      key={`${day.day}${series}`}
                      className={styles.bar}
                      data-series={series}
                      data-shown={index === shown ? 'true' : undefined}
                      x={start}
                      y={top}
                      width={geometry.barWidth - inset}
                      height={Math.max(1, bottom - top)}
                    />,
                  ]
                }),
              )}
            </g>
            <line className={styles.zero} x1={left} x2={right} y1={yBar(0)} y2={yBar(0)} />
            {SERIES.map((series) => (
              <path key={series} className={styles.line} data-series={series} d={geometry.paths[series]} />
            ))}
            {ends.map(({ series, y }) => (
              <text key={series} className={styles.endLabel} x={right + 6} y={y} dominantBaseline="middle">
                {LABELS[series]}
              </text>
            ))}
            {shown !== null && (
              <>
                <line className={styles.crosshair} x1={x(shown)} x2={x(shown)} y1={lineTop} y2={barBottom} />
                {SERIES.map((series) => {
                  const value = sum(days[shown]!, series)
                  return value === null ? null : (
                    <circle key={series} className={styles.dot} data-series={series} cx={x(shown)} cy={yLine(value)} r={4} />
                  )
                })}
              </>
            )}
          </g>
        </svg>
      </div>
      <div id={readoutId} role="status" className={styles.readout}>
        {shown !== null ? (
          <Readout day={days[shown]!} />
        ) : (
          <p className={styles.hint}>Tap or point at the chart, or focus it and use the arrow keys, to read a session.</p>
        )}
      </div>
      {/* The wrapper, not the table, is 1px wide: a table grows to fit its cells and would widen the page. */}
      <div className="sr-only">
        <table>
          <caption>FII and DII net buying by session, ₹ crore</caption>
          <thead>
            <tr>
              <th scope="col">Session</th>
              <th scope="col">FII net</th>
              <th scope="col">FII 20-session sum</th>
              <th scope="col">DII net</th>
              <th scope="col">DII 20-session sum</th>
            </tr>
          </thead>
          <tbody>
            {days.map((day) => (
              <tr key={day.day}>
                <th scope="row">{formatIstDate(day.day)}</th>
                <td>{formatCrore(day.fii?.net)}</td>
                <td>{formatCrore(day.fii_sum_20)}</td>
                <td>{formatCrore(day.dii?.net)}</td>
                <td>{formatCrore(day.dii_sum_20)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}

function Readout({ day }: { day: FlowDay }) {
  return (
    <>
      <p className={styles.readoutName}>
        <strong>{formatIstDate(day.day)}</strong>
      </p>
      <dl className={styles.values}>
        {SERIES.map((series) => {
          const figure = day[series]
          const total = series === 'fii' ? day.fii_sum_20 : day.dii_sum_20
          return (
            <div key={series}>
              <dt>{LABELS[series]} net</dt>
              <dd>{figure ? <Change kind="crore" value={figure.net} /> : 'Not stored'}</dd>
              <dt>{LABELS[series]} 20-session sum</dt>
              <dd>{total === null ? 'Fewer than 20 sessions' : <Change kind="crore" value={total} />}</dd>
            </div>
          )
        })}
      </dl>
    </>
  )
}
