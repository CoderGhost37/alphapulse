import Big from 'big.js'

// Money and quantities arrive from the API as decimal strings. They go through big.js
// (arbitrary-precision decimal) or plain string handling here and never through a JS
// number, so display never loses a paisa to binary floating point.

const MINUS = '−'
const RUPEE = '₹'
const MISSING = '–'
const LAKH = new Big('100000')
const CRORE = new Big('10000000')

const DECIMAL = /^[+-]?\d+(\.\d+)?$/

export type Sign = 'up' | 'down' | 'flat'

function parse(value: string): Big {
  const trimmed = value.trim()
  if (!DECIMAL.test(trimmed)) {
    throw new TypeError(`Not a decimal string: ${JSON.stringify(value)}`)
  }
  return new Big(trimmed)
}

// Indian grouping: the last three digits, then pairs (12,34,567).
function groupIndian(digits: string): string {
  if (digits.length <= 3) return digits
  const head = digits.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',')
  return `${head},${digits.slice(-3)}`
}

function groupFixed(abs: Big, decimals: number): string {
  const [whole = '0', fraction] = abs.round(decimals, Big.roundHalfUp).toFixed(decimals).split('.')
  const grouped = groupIndian(whole)
  return fraction === undefined ? grouped : `${grouped}.${fraction}`
}

function signOf(rounded: Big): Sign {
  const cmp = rounded.cmp(0)
  return cmp > 0 ? 'up' : cmp < 0 ? 'down' : 'flat'
}

function signSymbol(sign: Sign, signed: boolean): string {
  if (sign === 'down') return MINUS
  return signed && sign === 'up' ? '+' : ''
}

/** The sign of a decimal string after rounding, so -0.004 shown as 0.00 is flat. */
export function signOfDecimal(value: string, decimals = 2): Sign {
  return signOf(parse(value).round(decimals, Big.roundHalfUp))
}

export interface ChangeBetween {
  /** `to` minus `from`, every digit kept. */
  diff: string
  /** The change as a percent of `from`, to 2 places, or null when `from` is zero. */
  percent: string | null
}

/** The change from one decimal string to another, for `Change`. */
export function changeBetween(from: string, to: string): ChangeBetween {
  const start = parse(from)
  const diff = parse(to).minus(start)
  return {
    diff: diff.toFixed(),
    percent: start.eq(0) ? null : diff.div(start).times(100).round(2, Big.roundHalfUp).toFixed(2),
  }
}

export interface InrOptions {
  /** Always show + for gains. Negatives always show the minus sign. */
  signed?: boolean
  /** Use lakh and crore suffixes from 1 lakh up. For KPI totals and axes, never for lots or tax. */
  compact?: boolean
}

/** Formats a decimal string as rupees: `₹12,34,567.89`, `−₹830.00`, `₹1.25 Cr` when compact. */
export function formatInr(value: string | null | undefined, options: InrOptions = {}): string {
  if (value == null) return MISSING
  const amount = parse(value)
  const rounded = amount.round(2, Big.roundHalfUp)
  const prefix = `${signSymbol(signOf(rounded), options.signed ?? false)}${RUPEE}`
  const abs = amount.abs()

  if (options.compact && abs.gte(CRORE)) {
    return `${prefix}${abs.div(CRORE).round(2, Big.roundHalfUp).toFixed(2)} Cr`
  }
  if (options.compact && abs.gte(LAKH)) {
    return `${prefix}${abs.div(LAKH).round(2, Big.roundHalfUp).toFixed(2)} L`
  }
  return `${prefix}${groupFixed(rounded.abs(), 2)}`
}

const SMALLEST_CRORE = new Big('0.005')

/**
 * Formats an amount in crore of rupees, sent as a decimal string: `₹1,06,346.15 Cr`, or
 * `+₹1,06,346.15 Cr` when signed. A positive amount that would show as `₹0.00 Cr` shows as
 * `<₹0.01 Cr` instead.
 */
export function formatCrore(value: string | null | undefined, options: Pick<InrOptions, 'signed'> = {}): string {
  if (value == null) return MISSING
  const amount = parse(value)
  if (amount.gt(0) && amount.lt(SMALLEST_CRORE)) return `${options.signed ? '+' : ''}<${RUPEE}0.01 Cr`
  return `${formatInr(value, { signed: options.signed ?? false })} Cr`
}

export interface QuantityOptions {
  /** Round to this many places. By default the digits the API sent are kept as they are. */
  decimals?: number
}

/** Formats units or share counts with Indian grouping. Keeps the precision the API sent. */
export function formatQuantity(
  value: string | null | undefined,
  options: QuantityOptions = {},
): string {
  if (value == null) return MISSING
  const amount = parse(value)
  const sign = amount.cmp(0) < 0 ? MINUS : ''
  if (options.decimals !== undefined) {
    return `${sign}${groupFixed(amount.abs(), options.decimals)}`
  }
  // String handling, not Big: Big drops trailing zeros and "100.250" must stay as sent.
  const [whole = '0', fraction] = value.trim().replace(/^[+-]/, '').split('.')
  const grouped = groupIndian(whole.replace(/^0+(?=\d)/, ''))
  return `${sign}${fraction === undefined ? grouped : `${grouped}.${fraction}`}`
}

/** A NAV per unit as AMFI states it, every digit kept: `₹1,234.5678`. */
export function formatNav(value: string | null | undefined): string {
  if (value == null) return MISSING
  return `${RUPEE}${formatQuantity(value)}`
}

export interface PercentOptions {
  signed?: boolean
  /** Two places for returns and day change, one for allocation weights. */
  decimals?: number
}

/** Formats a percentage already in percent units: "1.24" becomes `1.24%`. */
export function formatPercent(
  value: string | null | undefined,
  options: PercentOptions = {},
): string {
  if (value == null) return MISSING
  const decimals = options.decimals ?? 2
  const rounded = parse(value).round(decimals, Big.roundHalfUp)
  const prefix = signSymbol(signOf(rounded), options.signed ?? false)
  return `${prefix}${groupFixed(rounded.abs(), decimals)}%`
}

const IST = 'Asia/Kolkata'
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/

const istFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: IST,
  year: 'numeric',
  month: 'numeric',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})

type Instant = string | number | Date

function istParts(value: Instant): Record<string, string> {
  const instant = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(instant.getTime())) {
    throw new TypeError(`Not an ISO timestamp: ${JSON.stringify(value)}`)
  }
  return Object.fromEntries(istFormat.formatToParts(instant).map((p) => [p.type, p.value]))
}

function dateText(day: string, month: string, year: string): string {
  return `${Number(day)} ${MONTHS[Number(month) - 1]} ${year}`
}

/**
 * A market date such as `2026-11-14` is already an IST calendar date and is shown as is.
 * A timestamp with an offset or Z is converted to IST first.
 */
export function formatIstDate(value: string | null | undefined): string {
  if (value == null) return MISSING
  const dateOnly = DATE_ONLY.exec(value)
  if (dateOnly) return dateText(dateOnly[3]!, dateOnly[2]!, dateOnly[1]!)
  const parts = istParts(value)
  return dateText(parts.day!, parts.month!, parts.year!)
}

/** The month of a market date or a stored period month, `Mar 2026`. */
export function formatIstMonth(value: string | null | undefined): string {
  if (value == null) return MISSING
  const dateOnly = DATE_ONLY.exec(value)
  if (!dateOnly) throw new TypeError(`Not a date: ${JSON.stringify(value)}`)
  return `${MONTHS[Number(dateOnly[2]) - 1]} ${dateOnly[1]}`
}

/** The IST market date of an instant, `2026-11-23`, to compare with a stored session's day. */
export function istDateOf(value: Instant): string {
  const parts = istParts(value)
  return `${parts.year}-${parts.month!.padStart(2, '0')}-${parts.day!.padStart(2, '0')}`
}

/** `15:29:58 IST` from an ISO string, epoch milliseconds or a Date. Seconds are kept because feed freshness is judged in seconds. */
export function formatIstTime(value: Instant | null | undefined): string {
  if (value == null) return MISSING
  const parts = istParts(value)
  return `${parts.hour}:${parts.minute}:${parts.second} IST`
}

/** `15:30 IST`: a time of day to the minute, such as a session's close. */
export function formatIstClock(value: Instant | null | undefined): string {
  if (value == null) return MISSING
  const parts = istParts(value)
  return `${parts.hour}:${parts.minute} IST`
}

/** An as-of stamp: a bare market date stays a date, a timestamp shows its IST time. */
export function formatAsOf(value: string): string {
  return DATE_ONLY.test(value) ? formatIstDate(value) : formatIstDateTime(value)
}

/** `15 Nov 2026, 15:29 IST`. */
export function formatIstDateTime(value: Instant | null | undefined): string {
  if (value == null) return MISSING
  const parts = istParts(value)
  return `${dateText(parts.day!, parts.month!, parts.year!)}, ${parts.hour}:${parts.minute} IST`
}

/** Formats a whole or half score from −2 to +2, such as a theme's strength: `+2`, `−0.5`, `0`. */
export function formatScore(value: string | null | undefined): string {
  if (value == null) return MISSING
  const amount = parse(value)
  return `${signSymbol(signOf(amount), true)}${amount.abs().toFixed()}`
}

/**
 * Formats US dollars paid to a provider, sent as a decimal string, with at least two places and
 * every place the API sent: `US$10.00`, `US$0.0077`.
 */
export function formatUsd(value: string | null | undefined): string {
  if (value == null) return MISSING
  const amount = parse(value)
  const places = Math.max(2, value.trim().split('.')[1]?.length ?? 0)
  return `${amount.lt(0) ? MINUS : ''}US$${groupFixed(amount.abs(), places)}`
}

/** Formats a difference of two percentages, in percentage points: `+1.50 pp`, `−3.58 pp`. */
export function formatPoints(value: string | null | undefined, decimals = 2): string {
  if (value == null) return MISSING
  const rounded = parse(value).round(decimals, Big.roundHalfUp)
  return `${signSymbol(signOf(rounded), true)}${groupFixed(rounded.abs(), decimals)} pp`
}

/** Formats a Z-score, a contribution or a composite, always signed: `+1.57`, `−0.40`, `0.00`. */
export function formatZ(value: string | null | undefined, decimals = 2): string {
  if (value == null) return MISSING
  const rounded = parse(value).round(decimals, Big.roundHalfUp)
  return `${signSymbol(signOf(rounded), true)}${groupFixed(rounded.abs(), decimals)}`
}

/** Formats a ratio such as a relative-strength trend, unsigned, to fixed places: `1.0653`, `0.9000`. */
export function formatRatio(value: string | null | undefined, decimals = 4): string {
  if (value == null) return MISSING
  const rounded = parse(value).round(decimals, Big.roundHalfUp)
  return `${rounded.lt(0) ? MINUS : ''}${groupFixed(rounded.abs(), decimals)}`
}

/**
 * Formats a stored statistic, such as a center, scale or weight, with every significant place
 * and none of the padding: `1.044428333333`, `0.75`, `−3`.
 */
export function formatExact(value: string | null | undefined): string {
  if (value == null) return MISSING
  const amount = parse(value)
  return `${amount.lt(0) ? MINUS : ''}${amount.abs().toFixed()}`
}

/** A rate as stated, with every significant place and a percent sign: `12.5%`, `20%`. */
export function formatRate(value: string | null | undefined): string {
  if (value == null) return MISSING
  return `${formatExact(value)}%`
}

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

/** A market date with its weekday, `Sun 1 Feb 2026`. The date is already IST and is not shifted. */
export function formatIstWeekdayDate(day: string): string {
  const match = DATE_ONLY.exec(day)
  if (!match) throw new TypeError(`Not a date: ${JSON.stringify(day)}`)
  const weekday = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))).getUTCDay()
  return `${WEEKDAYS[weekday]} ${formatIstDate(day)}`
}

/** A session's hours in IST, `09:15 to 15:30 IST`. */
export function formatIstHours(opens: Instant, closes: Instant): string {
  const from = istParts(opens)
  const to = istParts(closes)
  return `${from.hour}:${from.minute} to ${to.hour}:${to.minute} IST`
}

/** A length of time: `0.4 s`, `42 s`, `3 min 26 s`, `2 h 5 min`, `12 h`, `6 days`. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return MISSING
  if (seconds < 10) return `${seconds.toFixed(1)} s`
  const whole = Math.round(seconds)
  if (whole < 60) return `${whole} s`
  if (whole < 3600) return `${Math.floor(whole / 60)} min ${whole % 60} s`
  const hours = Math.floor(whole / 3600)
  const minutes = Math.floor((whole % 3600) / 60)
  if (hours >= 48 && whole % 86_400 === 0) return `${hours / 24} days`
  return minutes === 0 ? `${hours} h` : `${hours} h ${minutes} min`
}

/** A file size in decimal units: `512 B`, `32.8 KB`, `1.9 MB`. */
export function formatBytes(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`
  if (bytes < 1_000_000) return `${(bytes / 1000).toFixed(1)} KB`
  return `${(bytes / 1_000_000).toFixed(1)} MB`
}

export interface RupeesOptions {
  /** `down` for a limit, so a shown limit is never above the real one. */
  round?: 'nearest' | 'down'
}

/** Whole rupees, for a share price or a total read at a glance: `₹1,402`, `₹7,00,000`. */
export function formatRupees(value: string | null | undefined, options: RupeesOptions = {}): string {
  if (value == null) return MISSING
  const whole = parse(value).round(0, options.round === 'down' ? Big.roundDown : Big.roundHalfUp)
  return `${signSymbol(signOf(whole), false)}${RUPEE}${groupFixed(whole.abs(), 0)}`
}

/** An order's rough size, to three significant figures: `₹56,000`, `₹1,08,000`, `₹412`. */
export function formatAboutInr(value: string | null | undefined): string {
  if (value == null) return MISSING
  const amount = parse(value).abs()
  const digits = amount.round(0, Big.roundHalfUp).toFixed(0).length
  if (digits <= 3) return formatRupees(value)
  const unit = new Big(10).pow(digits - 3)
  return `${RUPEE}${groupFixed(amount.div(unit).round(0, Big.roundHalfUp).times(unit), 0)}`
}

/** A share of his money in percent units, to two places at most with no padding: `10%`, `6.2%`, `3.24%`. */
export function formatShare(value: string | null | undefined): string {
  if (value == null) return MISSING
  return `${parse(value).round(2, Big.roundHalfUp).toFixed()}%`
}

/** A count of shares, `1 share`, `39 shares`, `1,250 shares`. A decimal string keeps its significant places only. */
export function formatShares(value: string | number): string {
  const count = parse(String(value))
  const text = formatQuantity(count.toFixed())
  return `${text} ${count.eq(1) ? 'share' : 'shares'}`
}

const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
const YEAR_MONTH = /^(\d{4})-(\d{2})$/

/** A disclosed month sent as `YYYY-MM`: `October 2026`, or `October` without the year. */
export function formatMonthName(value: string, options: { year?: boolean } = {}): string {
  const match = YEAR_MONTH.exec(value)
  const name = match ? MONTH_NAMES[Number(match[2]) - 1] : undefined
  if (!match || !name) throw new TypeError(`Not a year and month: ${JSON.stringify(value)}`)
  return options.year === false ? name : `${name} ${match[1]}`
}

/** Months in a row, `3`, or `At least 2` when the run may have started earlier. A dash when there is none. */
export function formatMonthsRunning(streak: { months: number; may_be_longer: boolean } | null | undefined): string {
  if (streak == null) return MISSING
  return streak.may_be_longer ? `At least ${streak.months}` : String(streak.months)
}

/** The IST day and short month of an instant, `19 Nov`, for a dated list within the year. */
export function formatIstDayMonth(value: Instant): string {
  const parts = istParts(value)
  return `${Number(parts.day)} ${MONTHS[Number(parts.month) - 1]}`
}
