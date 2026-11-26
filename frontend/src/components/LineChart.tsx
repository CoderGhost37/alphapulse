import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { changeBetween, signOfDecimal } from '../lib/format'
import { niceTicks } from '../lib/ticks'
import { useWidth } from '../lib/useWidth'
import { Change } from './Change'
import styles from './LineChart.module.css'

export interface LinePoint {
  /** Axis and tooltip label, such as `2025`, `Sep 2026` or `Q4 FY 2025-26`. */
  label: string
  /** The exact value as text, shown in the tooltip and end label. */
  value: string
}

interface LineChartProps {
  /** Read by screen readers in place of the drawing. The table view carries every value. */
  summary: string
  /** Oldest first. */
  points: readonly LinePoint[]
  unit: string
  /**
   * `price` colours the line gain or loss by its change over the drawn points and adds that change
   * to the tooltip. A `series` line keeps the brand series colour, never green or red.
   */
  tone?: 'series' | 'price'
  /**
   * A second line drawn against the same axis, such as an index beside a book, with one value
   * per point. `name` names the first line and `compare.name` the second in the legend.
   */
  name?: string
  compare?: { name: string; values: readonly string[] }
  /**
   * One labelled point at the last label against the same axis, such as a value known only for
   * today, drawn as a diamond and named in the legend.
   */
  mark?: { name: string; value: string }
  /** The drawing's height in pixels, for a small chart in a narrow card. */
  height?: number
  /** Shows a value in the end label and the readout, such as whole rupees. The exact text when left out. */
  format?: (value: string) => string
}

const DEFAULT_WIDTH = 720
const HEIGHT = 240
const PAD = { top: 16, bottom: 28, left: 52, right: 12 }
const TOP_LABEL = 24
// Widths of one character of the mono axis text (11px) and end tag (12px, bold), rounded up.
const AXIS_CHAR = 6.7
const END_CHAR = 7.4
const LABEL_GAP = 12
const TAG = { height: 20, padX: 6, gap: 8 }

function tickText(value: number): string {
  return value.toLocaleString('en-IN', { maximumFractionDigits: 2 })
}

function shortValue(value: string): string {
  return Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })
}

/** Centred on the crosshair, but anchored inward near an edge so it stays inside the card. */
function tooltipPosition(at: number) {
  const shift = at < 0.2 ? '0%' : at > 0.8 ? '-100%' : '-50%'
  return { left: `${at * 100}%`, transform: `translateX(${shift})` }
}

function layout(points: readonly LinePoint[], width: number, height: number, compare: readonly string[] = [], mark?: string, format?: (value: string) => string) {
  const values = points.map((point) => Number(point.value))
  const other = mark === undefined ? compare.map(Number) : [...compare.map(Number), Number(mark)]
  const last = points.length - 1
  const ticks = niceTicks(Math.min(...values, ...other), Math.max(...values, ...other))
  const left = Math.max(PAD.left, ...ticks.map((tick) => tickText(tick).length * AXIS_CHAR + 8))
  const endText = format ? format(points[last]?.value ?? '0') : shortValue(points[last]?.value ?? '0')
  const tagWidth = endText.length * END_CHAR + 2 * TAG.padX
  const beside = TAG.gap + tagWidth + 2
  const endBeside = width - left - beside >= width * 0.6
  const plotWidth = width - left - (endBeside ? beside : PAD.right)
  const top = endBeside ? PAD.top : TOP_LABEL + 6
  const plotHeight = height - top - PAD.bottom
  const low = ticks[0]!
  const high = ticks[ticks.length - 1]!
  const x = (index: number) => left + (last === 0 ? plotWidth / 2 : (index / last) * plotWidth)
  const y = (value: number) => top + plotHeight - ((value - low) / (high - low)) * plotHeight
  const path = values
    .map((value, index) => `${index === 0 ? 'M' : 'L'}${x(index).toFixed(1)},${y(value).toFixed(1)}`)
    .join('')
  const comparePath = compare
    .map(Number)
    .map((value, index) => `${index === 0 ? 'M' : 'L'}${x(index).toFixed(1)},${y(value).toFixed(1)}`)
    .join('')
  const bottom = (top + plotHeight).toFixed(1)
  const area = `${path}L${x(last).toFixed(1)},${bottom}L${x(0).toFixed(1)},${bottom}Z`

  const slot = Math.max(...points.map((point) => point.label.length)) * AXIS_CHAR + LABEL_GAP
  const labelEvery = Math.max(1, Math.ceil(points.length / 6), Math.ceil((slot * last) / plotWidth))
  const xLabels = points
    .map((point, index) => ({ index, label: point.label }))
    .filter(({ index }) => index % labelEvery === 0)

  // On a narrow card the latest value sits above the plot, over its point, where no line can reach it.
  const end = endBeside
    ? { text: endText, x: x(last) + TAG.gap, y: y(values[last]!), width: tagWidth }
    : { text: endText, x: x(last) - tagWidth, y: TOP_LABEL / 2, width: tagWidth }
  return { width, values, ticks, x, y, path, comparePath, area, xLabels, left, plotWidth, top, plotHeight, end }
}

const MARK_SIZE = 6

function diamond(cx: number, cy: number): string {
  return `M${cx.toFixed(1)},${(cy - MARK_SIZE).toFixed(1)}l${MARK_SIZE},${MARK_SIZE}l${-MARK_SIZE},${MARK_SIZE}l${-MARK_SIZE},${-MARK_SIZE}Z`
}

/** The one place a line's colour is chosen: `series`, or the sign of a price's change. */
function lineTone(tone: 'series' | 'price', points: readonly LinePoint[]) {
  if (tone === 'series' || points.length === 0) return 'series'
  return signOfDecimal(changeBetween(points[0]!.value, points[points.length - 1]!.value).diff)
}

export function LineChart({ summary, points, unit, tone = 'series', name, compare, mark, height = HEIGHT, format }: LineChartProps) {
  const tooltipId = useId()
  // A url(#id) fill reference is safest with plain characters, and useId adds punctuation.
  const gradientId = `area${useId().replace(/[^\w-]/g, '')}`
  const figureRef = useRef<HTMLElement>(null)
  const svgRef = useRef<SVGSVGElement>(null)
  const width = useWidth(figureRef, DEFAULT_WIDTH)
  // A tap, a click or the keyboard pins a point until another is chosen; a mouse hover only previews.
  const [selected, setSelected] = useState<number | null>(null)
  const [hovered, setHovered] = useState<number | null>(null)
  const geometry = useMemo(() => layout(points, width, height, compare?.values, mark?.value, format), [points, width, height, compare?.values, mark?.value, format])
  const shownValue = (value: string) => (format ? format(value) : value)

  useEffect(() => {
    if (selected === null) return
    function clearOutside(event: globalThis.PointerEvent) {
      if (!figureRef.current?.contains(event.target as Node)) setSelected(null)
    }
    document.addEventListener('pointerdown', clearOutside)
    return () => document.removeEventListener('pointerdown', clearOutside)
  }, [selected])

  if (points.length === 0) return null
  const last = points.length - 1
  const shown = hovered ?? selected
  const change = tone === 'price' && shown !== null ? changeBetween(points[0]!.value, points[shown]!.value) : null

  function nearest(event: PointerEvent<SVGSVGElement>): number | null {
    const box = svgRef.current?.getBoundingClientRect()
    if (!box || box.width === 0) return null
    const plotX = ((event.clientX - box.left) / box.width) * geometry.width - geometry.left
    const index = Math.round((plotX / geometry.plotWidth) * last)
    return Math.min(last, Math.max(0, index))
  }

  function step(event: KeyboardEvent<SVGSVGElement>) {
    const moves: Record<string, (from: number) => number> = {
      ArrowLeft: (from) => from - 1,
      ArrowRight: (from) => from + 1,
      Home: () => 0,
      End: () => last,
    }
    const move = moves[event.key]
    if (!move) return
    event.preventDefault()
    setSelected(Math.min(last, Math.max(0, move(selected ?? last))))
  }

  return (
    <figure ref={figureRef} className={`${styles.figure} ${styles[lineTone(tone, points)]}`}>
      <svg
        ref={svgRef}
        className={styles.svg}
        width={geometry.width}
        height={height}
        viewBox={`0 0 ${geometry.width} ${height}`}
        role="img"
        aria-label={summary}
        aria-describedby={shown !== null ? tooltipId : undefined}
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
        <defs>
          <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" className={styles.areaTop} />
            <stop offset="1" className={styles.areaBottom} />
          </linearGradient>
        </defs>
        {geometry.ticks.map((tick) => (
          <g key={tick}>
            <line
              className={styles.grid}
              x1={geometry.left}
              x2={geometry.left + geometry.plotWidth}
              y1={geometry.y(tick)}
              y2={geometry.y(tick)}
            />
            <text className={styles.axis} x={geometry.left - 8} y={geometry.y(tick)} textAnchor="end" dominantBaseline="middle">
              {tickText(tick)}
            </text>
          </g>
        ))}
        {geometry.xLabels.map(({ index, label }) => (
          <text key={index} className={styles.axis} x={geometry.x(index)} y={height - 8} textAnchor="middle">
            {label}
          </text>
        ))}
        <path d={geometry.area} fill={`url(#${gradientId})`} />
        {compare && <path className={styles.compareLine} d={geometry.comparePath} />}
        <path className={styles.line} d={geometry.path} />
        <circle className={styles.dot} cx={geometry.x(last)} cy={geometry.y(geometry.values[last]!)} r={4} />
        {mark && <path className={styles.mark} d={diamond(geometry.x(last), geometry.y(Number(mark.value)))} />}
        <rect
          className={styles.tag}
          x={geometry.end.x}
          y={geometry.end.y - TAG.height / 2}
          width={geometry.end.width}
          height={TAG.height}
          rx={6}
        />
        <text
          className={styles.tagText}
          x={geometry.end.x + geometry.end.width / 2}
          y={geometry.end.y}
          textAnchor="middle"
          dominantBaseline="central"
        >
          {geometry.end.text}
        </text>
        {shown !== null && (
          <g aria-hidden>
            <line
              className={styles.crosshair}
              x1={geometry.x(shown)}
              x2={geometry.x(shown)}
              y1={geometry.top}
              y2={geometry.top + geometry.plotHeight}
            />
            <circle className={styles.dot} cx={geometry.x(shown)} cy={geometry.y(geometry.values[shown]!)} r={6} />
          </g>
        )}
      </svg>
      <div id={tooltipId} role="status" className={styles.readout}>
        {shown !== null ? (
          <div className={styles.tooltip} style={tooltipPosition(geometry.x(shown) / geometry.width)}>
            <span className={styles.key} aria-hidden />
            <strong className={styles.value}>{shownValue(points[shown]!.value)}</strong>
            {change && (
              <span className={styles.change}>
                <Change kind="inr" value={change.diff} />
                {change.percent !== null && (
                  <>
                    {' ('}
                    <Change kind="percent" value={change.percent} />)
                  </>
                )}
              </span>
            )}
            {mark && shown === last && (
              <>
                <span className={styles.markKey} aria-hidden />
                <span className={styles.compareValue}>
                  {shownValue(mark.value)} <span className={styles.label}>{mark.name}</span>
                </span>
              </>
            )}
            {compare && compare.values[shown] !== undefined && (
              <>
                <span className={styles.compareKey} aria-hidden />
                <span className={styles.compareValue}>
                  {shownValue(compare.values[shown]!)} <span className={styles.label}>{compare.name}</span>
                </span>
              </>
            )}
            <span className={styles.label}>
              <span className={styles.period}>{points[shown]!.label}</span> · {name ? `${name}, ` : ''}
              {unit}
            </span>
          </div>
        ) : (
          <p className={styles.placeholder}>Tap the chart to read a value</p>
        )}
      </div>
      {(compare || mark) && (
        <figcaption className={styles.legend}>
          <span>
            <span className={styles.key} aria-hidden /> {name}
          </span>
          {compare && (
            <span>
              <span className={styles.compareKey} aria-hidden /> {compare.name}
            </span>
          )}
          {mark && (
            <span>
              <span className={styles.markKey} aria-hidden /> {mark.name}
            </span>
          )}
        </figcaption>
      )}
    </figure>
  )
}
