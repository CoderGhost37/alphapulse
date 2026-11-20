const DAY_NUMBERS: Record<string, number> = { sun: 0, mon: 1, tue: 2, wed: 3, thu: 4, fri: 5, sat: 6 }
const DAY_NAMES = ['Sundays', 'Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays']
const WHOLE = /^\d+$/

function dayNumber(field: string): number | null {
  const day = WHOLE.test(field) ? Number(field) % 7 : DAY_NUMBERS[field.toLowerCase()]
  return day ?? null
}

/** The days a crontab day-of-week field names, or null for a shape this reader does not know. */
function days(field: string): number[] | null {
  if (field === '*') return [0, 1, 2, 3, 4, 5, 6]
  const found = new Set<number>()
  for (const part of field.split(',')) {
    const [first, last] = part.split('-')
    const from = dayNumber(first ?? '')
    const to = last === undefined ? from : dayNumber(last)
    if (from === null || to === null || to < from) return null
    for (let day = from; day <= to; day++) found.add(day)
  }
  return [...found].sort((a, b) => a - b)
}

function list(items: string[]): string {
  return items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`
}

function onDays(numbers: number[]): string {
  if (numbers.length === 7) return 'Daily'
  if (numbers.join() === '1,2,3,4,5') return 'Weekdays'
  if (numbers.join() === '0,6') return 'Saturdays and Sundays'
  const names = numbers.map((day) => DAY_NAMES[day]!)
  return list(names)
}

/**
 * A job's schedule in words, such as `Daily at 07:30 IST` or `Weekdays at 16:00 and 17:00 IST`.
 * A schedule of several crontab lines joined by `;` runs at the slots of each, so each is put in
 * words. A line it cannot put in words comes back as the line itself, read in IST.
 */
export function describeSchedule(schedule: string): string {
  const [first, ...rest] = schedule.split(';').map((line) => describeLine(line.trim()))
  return [first!, ...rest.map((words) => `plus ${words.charAt(0).toLowerCase()}${words.slice(1)}`)].join(', ')
}

function describeLine(line: string): string {
  const fields = line.trim().split(/\s+/)
  const [minute, hour, dayOfMonth, month, dayOfWeek] = fields
  const fallback = `${line} (crontab, IST)`
  if (fields.length !== 5 || dayOfMonth !== '*' || month !== '*') return fallback
  const weekdays = days(dayOfWeek!)
  if (weekdays === null) return fallback

  const every = /^\*\/(\d+)$/.exec(minute!)
  if (every && hour === '*' && weekdays.length === 7) return `Every ${every[1]} minutes`
  if (!WHOLE.test(minute!)) return fallback
  const mm = minute!.padStart(2, '0')
  if (hour === '*') return weekdays.length === 7 ? `Hourly at :${mm}` : fallback

  const span = /^(\d+)-(\d+)$/.exec(hour!)
  if (span) {
    const [from, to] = [span[1]!.padStart(2, '0'), span[2]!.padStart(2, '0')]
    return `${onDays(weekdays)} hourly at :${mm} from ${from}:${mm} to ${to}:${mm} IST`
  }
  const hours = hour!.split(',')
  if (!hours.every((h) => WHOLE.test(h))) return fallback
  return `${onDays(weekdays)} at ${list(hours.map((h) => `${h.padStart(2, '0')}:${mm}`))} IST`
}
