import { useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import type { BacktestMonth, BacktestWindow } from '../api/sectors'
import { Change } from '../components/Change'
import { formatIstDate, formatIstMonth, formatPoints, formatZ, signOfDecimal } from '../lib/format'
import { niceTicks } from '../lib/ticks'
import { useWidth } from '../lib/useWidth'
import styles from './SectorBacktestCard.module.css'

/** One month's window over the chosen horizon. `index` is the month's place among every month tested. */
interface Row {
  index: number
  monthEnd: string
  window: BacktestWindow
}

/** A row whose window was tested, with the values the drawing needs as numbers. */
interface Plotted {
  row: Row
  spread: number
  cumulative: number
}

function horizonRows(months: readonly BacktestMonth[], horizon: number): Row[] {
  return months.flatMap((month, index) => {
    const window = month.windows.find((candidate) => candidate.months === horizon)
    return window ? [{ index, monthEnd: month.month_end, window }] : []
  })
}

function plotted(rows: readonly Row[]): Plotted[] {
  return rows.flatMap((row) => {
    const { spread, cumulative_spread: cumulative } = row.window
    return spread === null || cumulative === null ? [] : [{ row, spread: Number(spread), cumulative: Number(cumulative) }]
  })
}

const DEFAULT_WIDTH = 720
const AXIS_CHAR = 6.7
const TITLE_BAND = 22
const PANEL_GAP = 34
const AXIS_BAND = 24
const MAX_BAR = 24

function decimalsFor(ticks: readonly number[]): number {
  const step = Math.abs((ticks[1] ?? 1) - (ticks[0] ?? 0)) || 1
  return Math.max(0, Math.ceil(-Math.log10(step) - 1e-9))
}

function axis(values: readonly number[]) {
  const ticks = niceTicks(Math.min(0, ...values), Math.max(0, ...values))
  const decimals = decimalsFor(ticks)
  return { ticks, low: ticks[0]!, high: ticks[ticks.length - 1]!, text: (tick: number) => formatZ(tick.toFixed(decimals), decimals) }
}

function yearTicks(months: readonly BacktestMonth[], slot: number) {
  const yearWidth = slot * 12
  const every = [1, 2, 5, 10].find((step) => step * yearWidth >= 4 * AXIS_CHAR + 14) ?? 10
  return months.flatMap((month, index) => {
    const year = Number(month.month_end.slice(0, 4))
    const january = month.month_end.slice(5, 7) === '01'
    return january && year % every === 0 ? [{ index, year }] : []
  })
}

function layout(months: readonly BacktestMonth[], points: readonly Plotted[], width: number) {
  const bars = axis(points.map((point) => point.spread))
  const line = axis(points.map((point) => point.cumulative))
  const labels = [...bars.ticks.map(bars.text), ...line.ticks.map(line.text)]
  const left = Math.max(36, ...labels.map((label) => label.length * AXIS_CHAR + 10))
  const right = width - 12
  const plotWidth = right - left
  const panel = Math.round(Math.min(180, Math.max(120, width * 0.24)))
  const lineTop = TITLE_BAND
  const lineBottom = lineTop + panel
  const barTop = lineBottom + PANEL_GAP
  const barBottom = barTop + panel
  const height = barBottom + AXIS_BAND
  const slot = plotWidth / Math.max(1, months.length)
  const gap = slot >= 6 ? 2 : slot >= 3 ? 1 : 0
  const barWidth = Math.max(1, Math.min(MAX_BAR, slot - gap))

  const xLeft = (index: number) => left + index * slot
  const x = (index: number) => xLeft(index) + slot / 2
  const yLine = (value: number) => lineBottom - ((value - line.low) / (line.high - line.low)) * panel
  const yBar = (value: number) => barBottom - ((value - bars.low) / (bars.high - bars.low)) * panel
  const path = points
    .map((point, at) => `${at === 0 ? 'M' : 'L'}${x(point.row.index).toFixed(1)},${yLine(point.cumulative).toFixed(1)}`)
    .join('')

  return {
    width,
    height,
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
    path,
    bars,
    line,
    years: yearTicks(months, slot),
  }
}

function summaryText(rows: readonly Row[], points: readonly Plotted[], horizon: number): string {
  const first = rows[0]
  const last = rows[rows.length - 1]
  if (!first || !last) return `No month has a ${horizon}-month window yet.`
  const above = points.filter((point) => signOfDecimal(point.row.window.spread ?? '0') === 'up').length
  const below = points.filter((point) => signOfDecimal(point.row.window.spread ?? '0') === 'down').length
  const total = points[points.length - 1]?.row.window.cumulative_spread ?? null
  return `Top third less bottom third over ${horizon} months, by the month the window starts, from ${formatIstMonth(first.monthEnd)} to ${formatIstMonth(last.monthEnd)}: ${points.length} months tested, ${above} above 0 and ${below} below. The running total ends at ${formatPoints(total)}.`
}

interface BacktestChartProps {
  months: readonly BacktestMonth[]
  horizon: number
}

export function BacktestChart({ months, horizon }: BacktestChartProps) {
  const readoutId = useId()
  const frameRef = useRef<HTMLDivElement>(null)
  const svgRef = useRef<SVGSVGElement>(null)
  const width = useWidth(frameRef, DEFAULT_WIDTH)
  // A tap, a click or the keyboard pins a month until another is chosen; a mouse hover only previews.
  const [selected, setSelected] = useState<number | null>(null)
  const [hovered, setHovered] = useState<number | null>(null)
  const rows = useMemo(() => horizonRows(months, horizon), [months, horizon])
  const points = useMemo(() => plotted(rows), [rows])
  const geometry = useMemo(() => layout(months, points, width), [months, points, width])

  const last = rows.length - 1
  const shownAt = hovered ?? selected
  const shown = shownAt === null ? null : (rows[Math.min(last, shownAt)] ?? null)

  function nearest(event: PointerEvent<SVGSVGElement>): number | null {
    const box = svgRef.current?.getBoundingClientRect()
    if (!box || box.width === 0 || rows.length === 0) return null
    const plotX = ((event.clientX - box.left) / box.width) * geometry.width - geometry.left
    const index = Math.floor(plotX / geometry.slot)
    let best = 0
    for (let at = 1; at < rows.length; at += 1) {
      if (Math.abs(rows[at]!.index - index) < Math.abs(rows[best]!.index - index)) best = at
    }
    return best
  }

  function step(event: KeyboardEvent<SVGSVGElement>) {
    const moves: Record<string, (from: number) => number> = {
      ArrowLeft: (from) => from - 1,
      ArrowRight: (from) => from + 1,
      PageUp: (from) => from - 12,
      PageDown: (from) => from + 12,
      Home: () => 0,
      End: () => last,
    }
    const move = moves[event.key]
    if (!move) return
    event.preventDefault()
    setSelected(Math.min(last, Math.max(0, move(selected ?? last))))
  }

  if (rows.length === 0) return <p className={styles.hint}>No month has a {horizon}-month window yet.</p>

  const { left, right, lineTop, lineBottom, barTop, barBottom, x, xLeft, yLine, yBar, bars, line } = geometry
  const zeroBar = yBar(0)
  const shownPoint = shown ? points.find((point) => point.row === shown) : undefined

  return (
    <figure className={styles.figure}>
      <ul className={styles.legend} aria-label="Key">
        <li>
          <span className={styles.swatch} data-sign="up" aria-hidden />
          Top third ahead
        </li>
        <li>
          <span className={styles.swatch} data-sign="down" aria-hidden />
          Bottom third ahead
        </li>
        <li>
          <span className={styles.lineKey} aria-hidden />
          Running total of spreads
        </li>
      </ul>
      <div ref={frameRef} className={styles.frame}>
        <svg
          ref={svgRef}
          className={styles.svg}
          width={geometry.width}
          height={geometry.height}
          viewBox={`0 0 ${geometry.width} ${geometry.height}`}
          role="img"
          aria-label={summaryText(rows, points, horizon)}
          aria-describedby={shown ? readoutId : undefined}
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
              Running total of spreads, pp
            </text>
            <text className={styles.panelTitle} x={left} y={barTop - 10}>
              Spread each month, pp
            </text>
            {geometry.years.map(({ index, year }) => (
              <g key={year}>
                <line className={styles.grid} x1={xLeft(index)} x2={xLeft(index)} y1={lineTop} y2={lineBottom} />
                <line className={styles.grid} x1={xLeft(index)} x2={xLeft(index)} y1={barTop} y2={barBottom} />
                <text className={styles.tick} x={xLeft(index)} y={barBottom + 16} textAnchor="middle">
                  {year}
                </text>
              </g>
            ))}
            {line.ticks.map((tick) => (
              <g key={`line${tick}`}>
                <line
                  className={tick === 0 ? styles.zero : styles.grid}
                  x1={left}
                  x2={right}
                  y1={yLine(tick)}
                  y2={yLine(tick)}
                />
                <text className={styles.tick} x={left - 8} y={yLine(tick)} textAnchor="end" dominantBaseline="middle">
                  {line.text(tick)}
                </text>
              </g>
            ))}
            {bars.ticks.map((tick) => (
              <g key={`bar${tick}`}>
                <line className={styles.grid} x1={left} x2={right} y1={yBar(tick)} y2={yBar(tick)} />
                <text className={styles.tick} x={left - 8} y={yBar(tick)} textAnchor="end" dominantBaseline="middle">
                  {bars.text(tick)}
                </text>
              </g>
            ))}
            <g className={styles.bars} data-active={shown ? 'true' : undefined}>
              {points.map((point) => {
                const top = yBar(Math.max(0, point.spread))
                const bottom = yBar(Math.min(0, point.spread))
                const offset = (geometry.slot - geometry.barWidth) / 2
                return (
                  <rect
                    key={point.row.index}
                    className={styles.bar}
                    data-sign={signOfDecimal(point.row.window.spread ?? '0')}
                    data-shown={point.row === shown ? 'true' : undefined}
                    x={xLeft(point.row.index) + offset}
                    y={top}
                    width={geometry.barWidth}
                    height={Math.max(1, bottom - top)}
                  />
                )
              })}
            </g>
            <line className={styles.zero} x1={left} x2={right} y1={zeroBar} y2={zeroBar} />
            <path className={styles.line} d={geometry.path} />
            {points.length > 0 && (
              <circle
                className={styles.dot}
                cx={x(points[points.length - 1]!.row.index)}
                cy={yLine(points[points.length - 1]!.cumulative)}
                r={4}
              />
            )}
            {shown && (
              <>
                <line className={styles.crosshair} x1={x(shown.index)} x2={x(shown.index)} y1={lineTop} y2={barBottom} />
                {shownPoint && <circle className={styles.dot} cx={x(shown.index)} cy={yLine(shownPoint.cumulative)} r={5} />}
              </>
            )}
          </g>
        </svg>
      </div>
      <div id={readoutId} role="status" className={styles.readout}>
        {shown ? (
          <Readout row={shown} />
        ) : (
          <p className={styles.hint}>Tap or point at the chart, or focus it and use the arrow keys, to read a month.</p>
        )}
      </div>
      {/* The wrapper, not the table, is 1px wide: a table grows to fit its cells and would widen the page. */}
      <div className="sr-only">
        <table>
          <caption>{`Spread and running total by month, ${horizon}-month windows`}</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Window ends</th>
              <th scope="col">Spread</th>
              <th scope="col">Running total</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.index}>
                <th scope="row">{formatIstMonth(row.monthEnd)}</th>
                <td>{formatIstDate(row.window.end)}</td>
                <td>{row.window.spread === null ? 'Not tested' : formatPoints(row.window.spread)}</td>
                <td>{formatPoints(row.window.cumulative_spread)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}

function names(sectors: BacktestWindow['top']): string {
  return sectors.map((sector) => sector.name).join(', ')
}

function Readout({ row }: { row: Row }) {
  const { window } = row
  const period = `${formatIstDate(row.monthEnd)} to ${formatIstDate(window.end)}`
  if (window.spread === null) {
    return (
      <>
        <p className={styles.readoutName}>
          <strong>{formatIstMonth(row.monthEnd)}</strong>
          <span className={styles.readoutPeriod}>{period}</span>
        </p>
        <p className={styles.hint}>
          Not tested: {window.sectors === 1 ? '1 sector' : `${window.sectors} sectors`} had a composite and a return,
          fewer than 5.
        </p>
      </>
    )
  }
  return (
    <>
      <p className={styles.readoutName}>
        <strong>{formatIstMonth(row.monthEnd)}</strong>
        <span className={styles.readoutPeriod}>{period}</span>
      </p>
      <dl className={styles.values}>
        <div>
          <dt>Spread</dt>
          <dd>
            <Change kind="points" value={window.spread} />
          </dd>
        </div>
        <div>
          <dt>Running total</dt>
          <dd className="tabular">{formatPoints(window.cumulative_spread)}</dd>
        </div>
        <div>
          <dt>Top third</dt>
          <dd>{window.top_return === null ? '–' : <Change kind="percent" value={window.top_return} />}</dd>
        </div>
        <div>
          <dt>Bottom third</dt>
          <dd>{window.bottom_return === null ? '–' : <Change kind="percent" value={window.bottom_return} />}</dd>
        </div>
        <div>
          <dt>Nifty 500</dt>
          <dd>{window.nifty_return === null ? '–' : <Change kind="percent" value={window.nifty_return} />}</dd>
        </div>
        <div>
          <dt>Top less Nifty 500</dt>
          <dd>{window.top_less_nifty === null ? '–' : <Change kind="points" value={window.top_less_nifty} />}</dd>
        </div>
      </dl>
      <p className={styles.thirds}>
        <span className={styles.thirdLabel}>
          Top {window.third} of {window.sectors}:
        </span>{' '}
        {names(window.top)}
      </p>
      <p className={styles.thirds}>
        <span className={styles.thirdLabel}>
          Bottom {window.third} of {window.sectors}:
        </span>{' '}
        {names(window.bottom)}
      </p>
    </>
  )
}
