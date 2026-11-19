import { useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type RefObject } from 'react'
import type { ResearchRun, SectorScore, SectorStage } from '../api/sectors'
import { Card } from '../components/Card'
import { formatIstDate, formatIstDateTime, formatRatio, formatZ } from '../lib/format'
import styles from './SectorRotationCard.module.css'
import { STAGES } from './stageLabels'

const STAGE_ORDER = [
  'starting',
  'just_started',
  'underway',
  'fading',
  'not_started',
] as const satisfies readonly SectorStage[]

// Names that rarely fit beside a point. The readout and the table always give the full name.
const SHORT_NAMES: Record<string, string> = {
  it: 'IT',
  autos: 'Autos',
  oil_gas: 'Oil and gas',
  media: 'Media',
  metals_mining: 'Metals',
  construction_materials: 'Constr. materials',
  consumer_durables: 'Cons. durables',
  consumer_services: 'Cons. services',
  capital_markets: 'Cap. markets',
}

interface Point {
  code: string
  name: string
  label: string
  stage: SectorStage
  early: boolean
  week: string | null
  trend: string
  momentum: string
  weeksAbove: number
  /** RS trend less 1, so both axes are centered on 0. */
  x: number
  y: number
}

interface Unstaged {
  reason: string
  names: string[]
}

function partition(sectors: readonly SectorScore[]): { points: Point[]; unstaged: Unstaged[] } {
  const points: Point[] = []
  const reasons = new Map<string, string[]>()
  for (const sector of sectors) {
    const { value, rs_trend: trend, rs_momentum: momentum } = sector.stage
    if (value === null || trend === null || momentum === null) {
      const reason = sector.stage.detail ?? 'No stage in this run.'
      reasons.set(reason, [...(reasons.get(reason) ?? []), sector.sector_name])
      continue
    }
    points.push({
      code: sector.sector_code,
      name: sector.sector_name,
      label: SHORT_NAMES[sector.sector_code] ?? sector.sector_name,
      stage: value,
      early: sector.early,
      week: sector.stage.week,
      trend,
      momentum,
      weeksAbove: sector.stage.weeks_above ?? 0,
      x: Number(trend) - 1,
      y: Number(momentum),
    })
  }
  // Left to right, so the arrow keys walk the chart in reading order.
  points.sort((a, b) => a.x - b.x || b.y - a.y)
  return { points, unstaged: [...reasons].map(([reason, names]) => ({ reason, names })) }
}

const DEFAULT_WIDTH = 640
const MONO_CHAR = 6.7
const LINE = 14
const DOT_R = 5
const RING_R = 9
const HIT_R = 12
const LABEL_GAP = 11

interface Box {
  x0: number
  y0: number
  x1: number
  y1: number
}

function overlaps(a: Box, b: Box): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1
}

// Inter at 11px, rounded up, so an estimate errs toward skipping a label rather than overlapping.
const NARROW = /[ .,'’:;!|ijlrtf()-]/
const WIDE = /[A-Z&mwMW]/

function textWidth(text: string): number {
  let width = 0
  for (const char of text) width += NARROW.test(char) ? 3.6 : WIDE.test(char) ? 8 : 6.4
  return width
}

function decimalsFor(step: number): number {
  return Math.max(0, Math.ceil(-Math.log10(step) - 1e-9))
}

/**
 * An axis from −extent to +extent, so the crosshair stays in the middle, with ticks at a clean
 * step through 0. Every other tick is dropped when the labels would touch.
 */
function symmetricAxis(extent: number, length: number, labelWidth: number) {
  const rough = extent / 3
  const power = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough)!
  const count = Math.floor(extent / step + 1e-9)
  const all = Array.from({ length: 2 * count + 1 }, (_, index) => index - count)
  const crowded = (step / (2 * extent)) * length < labelWidth + 12
  const shown = crowded ? all.filter((k) => k % 2 === 0) : all
  return {
    extent,
    ticks: shown.map((k) => Number((k * step).toPrecision(12))),
    decimals: decimalsFor(step),
  }
}

function quadrantLines(narrow: boolean) {
  return {
    topLeft: [STAGES.starting.name],
    topRight: narrow ? ['Just started', 'or underway'] : ['Just started or underway'],
    bottomRight: [STAGES.fading.name],
    bottomLeft: [STAGES.not_started.name],
  }
}

function layout(points: readonly Point[], width: number) {
  const height = Math.round(Math.min(440, Math.max(280, width * 0.68)))
  const xExtent = Math.max(0.01, ...points.map((point) => Math.abs(point.x) * 1.12))
  const yExtent = Math.max(0.005, ...points.map((point) => Math.abs(point.y) * 1.12))

  const yProbe = symmetricAxis(yExtent, height, 0)
  const yLabel = (tick: number) => formatZ(tick.toFixed(yProbe.decimals), yProbe.decimals)
  const left = Math.max(40, ...yProbe.ticks.map((tick) => yLabel(tick).length * MONO_CHAR + 10))
  const plot = { left, top: 28, right: width - 12, bottom: height - 40 }
  const plotWidth = plot.right - plot.left
  const plotHeight = plot.bottom - plot.top

  const yAxis = symmetricAxis(yExtent, plotHeight, LINE)
  const xProbe = symmetricAxis(xExtent, plotWidth, 0)
  const xLabel = (tick: number) => formatRatio((1 + tick).toFixed(xProbe.decimals), xProbe.decimals)
  const xAxis = symmetricAxis(xExtent, plotWidth, (xProbe.decimals + 2) * MONO_CHAR)

  const sx = (x: number) => plot.left + ((x + xExtent) / (2 * xExtent)) * plotWidth
  const sy = (y: number) => plot.bottom - ((y + yExtent) / (2 * yExtent)) * plotHeight

  const lines = quadrantLines(plotWidth < 340)
  const inset = 6
  const quadrants = [
    { key: 'tl', lines: lines.topLeft, x: plot.left + inset, y: plot.top + inset, anchor: 'start', fromBottom: false },
    { key: 'tr', lines: lines.topRight, x: plot.right - inset, y: plot.top + inset, anchor: 'end', fromBottom: false },
    { key: 'br', lines: lines.bottomRight, x: plot.right - inset, y: plot.bottom - inset, anchor: 'end', fromBottom: true },
    { key: 'bl', lines: lines.bottomLeft, x: plot.left + inset, y: plot.bottom - inset, anchor: 'start', fromBottom: true },
  ] as const
  const quadrantBoxes = quadrants.map((quadrant): Box => {
    const w = Math.max(...quadrant.lines.map(textWidth)) + 4
    const h = quadrant.lines.length * LINE
    const x0 = quadrant.anchor === 'start' ? quadrant.x : quadrant.x - w
    const y0 = quadrant.fromBottom ? quadrant.y - h : quadrant.y
    return { x0, y0, x1: x0 + w, y1: y0 + h }
  })

  const placed = placeLabels(points, sx, sy, plot, quadrantBoxes, xExtent, yExtent)

  return {
    width,
    height,
    plot,
    sx,
    sy,
    quadrants,
    placed,
    xTicks: xAxis.ticks.map((tick) => ({ tick, text: xLabel(tick) })),
    yTicks: yAxis.ticks.map((tick) => ({ tick, text: yLabel(tick) })),
  }
}

/**
 * Labels the outliers and early sectors first, right of the point, else left. A label that
 * would overlap another label, a point or a quadrant name is skipped; selecting the point
 * still names it.
 */
function placeLabels(
  points: readonly Point[],
  sx: (x: number) => number,
  sy: (y: number) => number,
  plot: { left: number; top: number; right: number; bottom: number },
  blocked: readonly Box[],
  xHigh: number,
  yHigh: number,
) {
  const dots = points.map((point): Box & { code: string } => {
    const cx = sx(point.x)
    const cy = sy(point.y)
    return { code: point.code, x0: cx - DOT_R - 1, y0: cy - DOT_R - 1, x1: cx + DOT_R + 1, y1: cy + DOT_R + 1 }
  })
  const reach = (point: Point) => Math.hypot(point.x / xHigh, point.y / yHigh)
  const queue = [...points].sort((a, b) => Number(b.early) - Number(a.early) || reach(b) - reach(a))
  const taken: Box[] = [...blocked]
  const placed = new Map<string, { x: number; y: number; anchor: 'start' | 'end' }>()
  for (const point of queue) {
    const cx = sx(point.x)
    const cy = sy(point.y)
    const w = textWidth(point.label)
    const gap = point.early ? RING_R + 3 : LABEL_GAP
    const sides = [
      { anchor: 'start' as const, x: cx + gap, box: { x0: cx + gap, x1: cx + gap + w } },
      { anchor: 'end' as const, x: cx - gap, box: { x0: cx - gap - w, x1: cx - gap } },
    ]
    for (const side of sides) {
      const box = { x0: side.box.x0 - 2, x1: side.box.x1 + 2, y0: cy - LINE / 2, y1: cy + LINE / 2 }
      const inside = box.x0 >= plot.left && box.x1 <= plot.right && box.y0 >= plot.top && box.y1 <= plot.bottom
      if (!inside) continue
      if (taken.some((other) => overlaps(box, other))) continue
      if (dots.some((dot) => dot.code !== point.code && overlaps(box, dot))) continue
      taken.push(box)
      placed.set(point.code, { x: side.x, y: cy, anchor: side.anchor })
      break
    }
  }
  return placed
}

function useWidth(ref: RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(DEFAULT_WIDTH)
  useLayoutEffect(() => {
    const element = ref.current
    if (!element || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      const measured = Math.floor(entry?.contentRect.width ?? 0)
      if (measured > 0) setWidth(measured)
    })
    observer.observe(element)
    return () => observer.disconnect()
  }, [ref])
  return width
}

function weeksText(weeks: number): string {
  return weeks === 1 ? '1 week' : `${weeks} weeks`
}

function pointName(point: Point): string {
  return `${point.name}, ${STAGES[point.stage].name}${point.early ? ', early' : ''}`
}

function summaryText(points: readonly Point[]): string {
  const counts = STAGE_ORDER.map((stage) => ({
    stage,
    count: points.filter((point) => point.stage === stage).length,
  }))
    .filter(({ count }) => count > 0)
    .map(({ stage, count }) => `${count} ${STAGES[stage].name.toLowerCase()}`)
  const early = points.filter((point) => point.early).length
  return `RS trend across, centered on 1, against RS momentum up, centered on 0, for ${points.length} sectors: ${counts.join(', ')}. ${early} early.`
}

export function SectorRotationCard({ run }: { run: ResearchRun | undefined }) {
  return (
    <Card
      title="Rotation"
      description="Each staged sector’s RS trend against its RS momentum, from the selected run. Right of the dashed line a sector beats the Nifty 500 against its own 26-week average; above it, that is improving over 4 weeks. A ring marks an early sector."
    >
      {run ? (
        <Rotation run={run} />
      ) : (
        <p className={styles.hint}>No run yet. Take one in Sector scores to see the rotation.</p>
      )}
    </Card>
  )
}

function Rotation({ run }: { run: ResearchRun }) {
  const { points, unstaged } = useMemo(() => partition(run.sectors), [run.sectors])
  const week = points[0]?.week ?? null
  const unstagedId = useId()
  return (
    <>
      <p className={styles.hint}>
        Run of {formatIstDateTime(run.run.taken_at)}
        {week && `, stage read in the week to ${formatIstDate(week)}`}.
      </p>
      {points.length > 0 ? (
        <RotationChart points={points} week={week} />
      ) : (
        <p className={styles.hint}>No sector has a stage in this run.</p>
      )}
      {unstaged.length > 0 && (
        <div>
          <h3 id={unstagedId} className={styles.subheading}>
            No stage
          </h3>
          <ul className={styles.unstaged} aria-labelledby={unstagedId}>
            {unstaged.map(({ reason, names }) => (
              <li key={reason}>
                <span className={styles.names}>{names.join(', ')}</span>: {reason}
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  )
}

function RotationChart({ points, week }: { points: readonly Point[]; week: string | null }) {
  const titleId = useId()
  const descId = useId()
  const frameRef = useRef<HTMLDivElement>(null)
  const pointRefs = useRef(new Map<string, SVGGElement>())
  const width = useWidth(frameRef)
  const [selected, setSelected] = useState<string | null>(null)
  const [hovered, setHovered] = useState<string | null>(null)
  const geometry = useMemo(() => layout(points, width), [points, width])

  const byCode = new Map(points.map((point) => [point.code, point]))
  const active = byCode.get(hovered ?? '') ?? byCode.get(selected ?? '') ?? null
  const tabStop = byCode.has(selected ?? '') ? selected : points[0]!.code
  const { plot, sx, sy } = geometry

  function choose(code: string) {
    setSelected(code)
    pointRefs.current.get(code)?.focus()
  }

  function step(event: KeyboardEvent<SVGGElement>, index: number) {
    const last = points.length - 1
    const moves: Record<string, number> = {
      ArrowRight: Math.min(last, index + 1),
      ArrowDown: Math.min(last, index + 1),
      ArrowLeft: Math.max(0, index - 1),
      ArrowUp: Math.max(0, index - 1),
      Home: 0,
      End: last,
    }
    const target = moves[event.key]
    if (target === undefined) return
    event.preventDefault()
    choose(points[target]!.code)
  }

  return (
    <figure className={styles.figure}>
      <ul className={styles.legend} aria-label="Key">
        {STAGE_ORDER.map((stage) => (
          <li key={stage}>
            <span className={styles.swatch} data-stage={stage} aria-hidden />
            {STAGES[stage].name}
          </li>
        ))}
        <li>
          <span className={styles.ringSwatch} aria-hidden />
          Early
        </li>
      </ul>
      <div ref={frameRef} className={styles.frame}>
        <svg
          className={styles.svg}
          width={geometry.width}
          height={geometry.height}
          viewBox={`0 0 ${geometry.width} ${geometry.height}`}
          role="group"
          aria-labelledby={titleId}
          aria-describedby={descId}
        >
          <title id={titleId}>
            {week ? `Sector rotation, week to ${formatIstDate(week)}` : 'Sector rotation'}
          </title>
          <desc id={descId}>{summaryText(points)}</desc>
          <g aria-hidden>
            {geometry.xTicks.map(({ tick, text }) => (
              <g key={`x${tick}`}>
                <line className={styles.grid} x1={sx(tick)} x2={sx(tick)} y1={plot.top} y2={plot.bottom} />
                <text className={styles.tick} x={sx(tick)} y={plot.bottom + 16} textAnchor="middle">
                  {text}
                </text>
              </g>
            ))}
            {geometry.yTicks.map(({ tick, text }) => (
              <g key={`y${tick}`}>
                <line className={styles.grid} x1={plot.left} x2={plot.right} y1={sy(tick)} y2={sy(tick)} />
                <text
                  className={styles.tick}
                  x={plot.left - 8}
                  y={sy(tick)}
                  textAnchor="end"
                  dominantBaseline="middle"
                >
                  {text}
                </text>
              </g>
            ))}
            <rect
              className={styles.plotFrame}
              x={plot.left}
              y={plot.top}
              width={plot.right - plot.left}
              height={plot.bottom - plot.top}
            />
            <line className={styles.axis} x1={sx(0)} x2={sx(0)} y1={plot.top} y2={plot.bottom} />
            <line className={styles.axis} x1={plot.left} x2={plot.right} y1={sy(0)} y2={sy(0)} />
            <text className={styles.axisTitle} x={plot.left} y={14}>
              RS momentum ↑
            </text>
            <text className={styles.axisTitle} x={plot.right} y={geometry.height - 4} textAnchor="end">
              RS trend →
            </text>
            {geometry.quadrants.map((quadrant) => (
              <text
                key={quadrant.key}
                className={styles.quadrant}
                x={quadrant.x}
                y={quadrant.fromBottom ? quadrant.y - (quadrant.lines.length - 1) * LINE : quadrant.y}
                textAnchor={quadrant.anchor}
                dominantBaseline={quadrant.fromBottom ? 'auto' : 'hanging'}
              >
                {quadrant.lines.map((line, index) => (
                  <tspan key={line} x={quadrant.x} dy={index === 0 ? 0 : LINE}>
                    {line}
                  </tspan>
                ))}
              </text>
            ))}
          </g>
          <g role="radiogroup" aria-label="Sectors">
            {points.map((point, index) => (
              <g
                key={point.code}
                ref={(element) => {
                  if (element) pointRefs.current.set(point.code, element)
                  else pointRefs.current.delete(point.code)
                }}
                className={styles.point}
                transform={`translate(${sx(point.x)},${sy(point.y)})`}
                role="radio"
                aria-checked={point.code === selected}
                aria-label={pointName(point)}
                tabIndex={point.code === tabStop ? 0 : -1}
                onFocus={() => setSelected(point.code)}
                onClick={() => choose(point.code)}
                onKeyDown={(event) => step(event, index)}
                onPointerEnter={(event) => {
                  if (event.pointerType === 'mouse') setHovered(point.code)
                }}
                onPointerLeave={() => setHovered(null)}
              >
                <circle className={styles.hit} r={HIT_R} />
                {point.early && <circle className={styles.ring} r={RING_R} />}
                <circle className={styles.dot} data-stage={point.stage} r={DOT_R} />
              </g>
            ))}
          </g>
          <g aria-hidden className={styles.labels}>
            {points.map((point) => {
              const at = geometry.placed.get(point.code)
              if (!at || point.code === active?.code) return null
              return (
                <text key={point.code} className={styles.label} x={at.x} y={at.y} textAnchor={at.anchor} dominantBaseline="middle">
                  {point.label}
                </text>
              )
            })}
          </g>
          {active && (
            <g aria-hidden className={styles.labels} transform={`translate(${sx(active.x)},${sy(active.y)})`}>
              <circle className={styles.halo} r={HIT_R} />
              <circle className={styles.dot} data-stage={active.stage} r={DOT_R + 1} />
            </g>
          )}
          {active && <ActiveLabel point={active} geometry={geometry} />}
        </svg>
      </div>
      <div role="status" className={styles.readout}>
        {active ? (
          <Readout point={active} />
        ) : (
          <p className={styles.hint}>Select a point, or tab to the chart and use the arrow keys, to read a sector’s values.</p>
        )}
      </div>
      {/* The wrapper, not the table, is 1px wide: a table grows to fit its cells and would widen the page. */}
      <div className="sr-only">
        <table>
          <caption>Sector rotation: RS trend and RS momentum by sector</caption>
          <thead>
            <tr>
              <th scope="col">Sector</th>
              <th scope="col">Stage</th>
              <th scope="col">RS trend</th>
              <th scope="col">RS momentum</th>
            </tr>
          </thead>
          <tbody>
            {points.map((point) => (
              <tr key={point.code}>
                <th scope="row">{point.name}</th>
                <td>{`${STAGES[point.stage].name}${point.early ? ', early' : ''}`}</td>
                <td>{formatRatio(point.trend)}</td>
                <td>{formatZ(point.momentum, 4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}

/** The selected point is always named, on whichever side has room inside the plot. */
function ActiveLabel({ point, geometry }: { point: Point; geometry: ReturnType<typeof layout> }) {
  const cx = geometry.sx(point.x)
  const cy = geometry.sy(point.y)
  const w = textWidth(point.name)
  const right = cx + HIT_R + 4 + w <= geometry.plot.right
  const y = Math.min(geometry.plot.bottom - LINE / 2, Math.max(geometry.plot.top + LINE / 2, cy))
  return (
    <text
      aria-hidden
      className={styles.activeLabel}
      x={right ? cx + HIT_R + 4 : cx - HIT_R - 4}
      y={y}
      textAnchor={right ? 'start' : 'end'}
      dominantBaseline="middle"
    >
      {point.name}
    </text>
  )
}

function Readout({ point }: { point: Point }) {
  return (
    <>
      <p className={styles.readoutName}>
        <span className={styles.swatch} data-stage={point.stage} aria-hidden />
        <strong>{point.name}</strong>
        <span className={styles.readoutStage}>{STAGES[point.stage].name}</span>
      </p>
      <dl className={styles.values}>
        <div>
          <dt>RS trend</dt>
          <dd className="tabular">{formatRatio(point.trend)}</dd>
        </div>
        <div>
          <dt>RS momentum</dt>
          <dd className="tabular">{formatZ(point.momentum, 4)}</dd>
        </div>
        <div>
          <dt>Weeks above 1</dt>
          <dd className="tabular">{weeksText(point.weeksAbove)}</dd>
        </div>
        <div>
          <dt>Early</dt>
          <dd>{point.early ? 'Yes' : 'No'}</dd>
        </div>
      </dl>
    </>
  )
}
