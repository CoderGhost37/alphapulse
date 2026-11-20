import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { niceTicks } from '../lib/ticks'
import { useWidth } from '../lib/useWidth'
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
}

const DEFAULT_WIDTH = 720
const HEIGHT = 240
const PAD = { top: 16, bottom: 28, left: 52, right: 12 }
const TOP_LABEL = 24
// Widths of one character of the mono axis text (11px) and end label (12px, bold), rounded up.
const AXIS_CHAR = 6.7
const END_CHAR = 7.4
const LABEL_GAP = 12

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

function layout(points: readonly LinePoint[], width: number) {
  const values = points.map((point) => Number(point.value))
  const last = points.length - 1
  const ticks = niceTicks(Math.min(...values), Math.max(...values))
  const left = Math.max(PAD.left, ...ticks.map((tick) => tickText(tick).length * AXIS_CHAR + 8))
  const endText = shortValue(points[last]?.value ?? '0')
  const beside = endText.length * END_CHAR + 14
  const endBeside = width - left - beside >= width * 0.6
  const plotWidth = width - left - (endBeside ? beside : PAD.right)
  const top = endBeside ? PAD.top : TOP_LABEL + 6
  const plotHeight = HEIGHT - top - PAD.bottom
  const low = ticks[0]!
  const high = ticks[ticks.length - 1]!
  const x = (index: number) => left + (last === 0 ? plotWidth / 2 : (index / last) * plotWidth)
  const y = (value: number) => top + plotHeight - ((value - low) / (high - low)) * plotHeight
  const path = values
    .map((value, index) => `${index === 0 ? 'M' : 'L'}${x(index).toFixed(1)},${y(value).toFixed(1)}`)
    .join('')

  const slot = Math.max(...points.map((point) => point.label.length)) * AXIS_CHAR + LABEL_GAP
  const labelEvery = Math.max(1, Math.ceil(points.length / 6), Math.ceil((slot * last) / plotWidth))
  const xLabels = points
    .map((point, index) => ({ index, label: point.label }))
    .filter(({ index }) => index % labelEvery === 0)

  // On a narrow card the latest value sits above the plot, over its point, where no line can reach it.
  const end = endBeside
    ? { text: endText, x: x(last) + 10, y: y(values[last]!), anchor: 'start' as const }
    : { text: endText, x: x(last), y: TOP_LABEL / 2, anchor: 'end' as const }
  return { width, values, ticks, x, y, path, xLabels, left, plotWidth, top, plotHeight, end }
}

export function LineChart({ summary, points, unit }: LineChartProps) {
  const tooltipId = useId()
  const figureRef = useRef<HTMLElement>(null)
  const svgRef = useRef<SVGSVGElement>(null)
  const width = useWidth(figureRef, DEFAULT_WIDTH)
  // A tap, a click or the keyboard pins a point until another is chosen; a mouse hover only previews.
  const [selected, setSelected] = useState<number | null>(null)
  const [hovered, setHovered] = useState<number | null>(null)
  const geometry = useMemo(() => layout(points, width), [points, width])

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
    <figure ref={figureRef} className={styles.figure}>
      <svg
        ref={svgRef}
        className={styles.svg}
        width={geometry.width}
        height={HEIGHT}
        viewBox={`0 0 ${geometry.width} ${HEIGHT}`}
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
          <text key={index} className={styles.axis} x={geometry.x(index)} y={HEIGHT - 8} textAnchor="middle">
            {label}
          </text>
        ))}
        <path className={styles.line} d={geometry.path} />
        <circle className={styles.dot} cx={geometry.x(last)} cy={geometry.y(geometry.values[last]!)} r={4} />
        <text
          className={styles.endLabel}
          x={geometry.end.x}
          y={geometry.end.y}
          textAnchor={geometry.end.anchor}
          dominantBaseline="middle"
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
            <circle className={styles.dot} cx={geometry.x(shown)} cy={geometry.y(geometry.values[shown]!)} r={5} />
          </g>
        )}
      </svg>
      <div id={tooltipId} role="status" className={styles.readout}>
        {shown !== null ? (
          <div className={styles.tooltip} style={tooltipPosition(geometry.x(shown) / geometry.width)}>
            <span className={styles.key} aria-hidden />
            <strong className={styles.value}>{points[shown]!.value}</strong>
            <span className={styles.label}>
              <span className={styles.period}>{points[shown]!.label}</span> · {unit}
            </span>
          </div>
        ) : (
          <p className={styles.placeholder}>Tap the chart to read a value</p>
        )}
      </div>
    </figure>
  )
}
