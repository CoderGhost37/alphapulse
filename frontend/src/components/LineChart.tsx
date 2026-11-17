import { useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { niceTicks } from '../lib/ticks'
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

const WIDTH = 720
const HEIGHT = 240
const PAD = { top: 16, right: 72, bottom: 28, left: 52 }
const PLOT_H = HEIGHT - PAD.top - PAD.bottom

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

export function LineChart({ summary, points, unit }: LineChartProps) {
  const tooltipId = useId()
  const svgRef = useRef<SVGSVGElement>(null)
  const [active, setActive] = useState<number | null>(null)

  const geometry = useMemo(() => {
    const values = points.map((point) => Number(point.value))
    const ticks = niceTicks(Math.min(...values), Math.max(...values))
    const left = Math.max(PAD.left, ...ticks.map((tick) => tickText(tick).length * 7 + 8))
    const plotWidth = WIDTH - left - PAD.right
    const low = ticks[0]!
    const high = ticks[ticks.length - 1]!
    const x = (index: number) =>
      left + (points.length === 1 ? plotWidth / 2 : (index / (points.length - 1)) * plotWidth)
    const y = (value: number) => PAD.top + PLOT_H - ((value - low) / (high - low)) * PLOT_H
    const path = values
      .map((value, index) => `${index === 0 ? 'M' : 'L'}${x(index).toFixed(1)},${y(value).toFixed(1)}`)
      .join('')
    const labelEvery = Math.max(1, Math.ceil(points.length / 6))
    const xLabels = points
      .map((point, index) => ({ index, label: point.label }))
      .filter(({ index }) => index % labelEvery === 0)
    return { values, ticks, x, y, path, xLabels, left, plotWidth }
  }, [points])

  if (points.length === 0) return null
  const last = points.length - 1
  const shown = active

  function pick(event: PointerEvent<SVGRectElement>) {
    const box = svgRef.current?.getBoundingClientRect()
    if (!box || box.width === 0) return
    const plotX = ((event.clientX - box.left) / box.width) * WIDTH - geometry.left
    const index = Math.round((plotX / geometry.plotWidth) * last)
    setActive(Math.min(last, Math.max(0, index)))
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
    setActive(Math.min(last, Math.max(0, move(active ?? last))))
  }

  return (
    <figure className={styles.figure}>
      <svg
        ref={svgRef}
        className={styles.svg}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={summary}
        aria-describedby={shown !== null ? tooltipId : undefined}
        tabIndex={0}
        onKeyDown={step}
        onFocus={() => setActive((current) => current ?? last)}
        onBlur={() => setActive(null)}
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
          x={geometry.x(last) + 10}
          y={geometry.y(geometry.values[last]!)}
          dominantBaseline="middle"
        >
          {shortValue(points[last]!.value)}
        </text>
        {shown !== null && (
          <g aria-hidden>
            <line
              className={styles.crosshair}
              x1={geometry.x(shown)}
              x2={geometry.x(shown)}
              y1={PAD.top}
              y2={PAD.top + PLOT_H}
            />
            <circle className={styles.dot} cx={geometry.x(shown)} cy={geometry.y(geometry.values[shown]!)} r={5} />
          </g>
        )}
        <rect
          className={styles.hit}
          x={geometry.left - 8}
          y={PAD.top}
          width={geometry.plotWidth + 16}
          height={PLOT_H}
          onPointerMove={pick}
          onPointerLeave={() => setActive(null)}
        />
      </svg>
      {shown !== null && (
        <div
          id={tooltipId}
          role="status"
          className={styles.tooltip}
          style={tooltipPosition(geometry.x(shown) / WIDTH)}
        >
          <span className={styles.key} aria-hidden />
          <strong className={styles.value}>{points[shown]!.value}</strong>
          <span className={styles.label}>
            <span className={styles.period}>{points[shown]!.label}</span> · {unit}
          </span>
        </div>
      )}
    </figure>
  )
}
