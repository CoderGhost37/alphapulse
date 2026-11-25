import { formatPercent } from '../lib/format'
import styles from './RingChart.module.css'

export interface RingSlice {
  key: string
  label: string
  /** The slice's share of the ring in percent units, as text. Drawing only; the legend shows `amount`. */
  percent: string
  /** The slice's amount already formatted, such as `₹1,25,000`. */
  amount: string
  /** Which of the brand's eight chart colours, 1 to 8, so a kind keeps its colour. By place when left out. */
  colour?: number
}

interface RingChartProps {
  /** Read by screen readers in place of the drawing. The legend carries every value. */
  summary: string
  slices: readonly RingSlice[]
  /** The figure in the middle of the ring, already formatted, and the word under it. */
  centre: { value: string; label: string }
}

const SIZE = 132
const STROKE = 18
const RADIUS = (SIZE - STROKE) / 2
const CIRCUMFERENCE = 2 * Math.PI * RADIUS
// A slice this small is still drawn, so a holding never vanishes from the ring.
const MIN_ARC = 2

/** The slice's colour by its place in the legend, from the brand's chart series. */
function sliceColour(slice: RingSlice, index: number): string {
  return `var(--ap-chart-${slice.colour ?? (index % 8) + 1})`
}

/**
 * A ring of shares of a whole, with a legend that names each slice with its amount and percent,
 * so no reader needs the colours. Hovering a slice shows its values too.
 */
export function RingChart({ summary, slices, centre }: RingChartProps) {
  const total = slices.reduce((sum, slice) => sum + Number(slice.percent), 0)
  const shares = slices.map((slice) => (total === 0 ? 0 : Number(slice.percent) / total))
  const arcs = slices.map((slice, index) => {
    const start = shares.slice(0, index).reduce((sum, share) => sum + share, 0) * CIRCUMFERENCE
    const length = Math.max(MIN_ARC, shares[index]! * CIRCUMFERENCE - (slices.length > 1 ? 2 : 0))
    return { slice, index, length, offset: -start }
  })
  return (
    <figure className={styles.figure}>
      <svg className={styles.svg} width={SIZE} height={SIZE} viewBox={`0 0 ${SIZE} ${SIZE}`} role="img" aria-label={summary}>
        <circle className={styles.track} cx={SIZE / 2} cy={SIZE / 2} r={RADIUS} strokeWidth={STROKE} />
        <g transform={`rotate(-90 ${SIZE / 2} ${SIZE / 2})`}>
          {arcs.map(({ slice, index, length, offset }) => (
            <circle
              key={slice.key}
              className={styles.arc}
              cx={SIZE / 2}
              cy={SIZE / 2}
              r={RADIUS}
              strokeWidth={STROKE}
              stroke={sliceColour(slice, index)}
              strokeDasharray={`${length} ${CIRCUMFERENCE - length}`}
              strokeDashoffset={offset}
            >
              <title>{`${slice.label}: ${slice.amount}, ${formatPercent(slice.percent, { decimals: 1 })}`}</title>
            </circle>
          ))}
        </g>
        <text className={styles.centreValue} x={SIZE / 2} y={SIZE / 2 - 4} textAnchor="middle">
          {centre.value}
        </text>
        <text className={styles.centreLabel} x={SIZE / 2} y={SIZE / 2 + 14} textAnchor="middle">
          {centre.label}
        </text>
      </svg>
      <figcaption>
        <ul className={styles.legend}>
          {slices.map((slice, index) => (
            <li key={slice.key} className={styles.item}>
              <span className={styles.key} style={{ background: sliceColour(slice, index) }} aria-hidden />
              <span className={styles.label}>{slice.label}</span>
              <span className={`${styles.amount} tabular`}>{slice.amount}</span>
              <span className={`${styles.percent} tabular`}>{formatPercent(slice.percent, { decimals: 1 })}</span>
            </li>
          ))}
        </ul>
      </figcaption>
    </figure>
  )
}
