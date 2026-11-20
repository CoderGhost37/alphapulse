import { describe, expect, it } from 'vitest'
import { describeSchedule } from './jobSchedule'

describe('describeSchedule', () => {
  it('puts every schedule in the job registry into words', () => {
    expect(describeSchedule('*/5 * * * *')).toBe('Every 5 minutes')
    expect(describeSchedule('7 * * * *')).toBe('Hourly at :07')
    expect(describeSchedule('30 7,10,21,23 * * *')).toBe('Daily at 07:30, 10:30, 21:30 and 23:30 IST')
    expect(describeSchedule('15 6 * * 1')).toBe('Mondays at 06:15 IST')
    expect(describeSchedule('0 16,17 * * mon-fri')).toBe('Weekdays at 16:00 and 17:00 IST')
    expect(describeSchedule('30 6 * * sun')).toBe('Sundays at 06:30 IST')
    expect(describeSchedule('30 9 * * sat,sun')).toBe('Saturdays and Sundays at 09:30 IST')
    expect(describeSchedule('0 8 * * 7')).toBe('Sundays at 08:00 IST')
  })

  it('shows a line it cannot read as the crontab line in IST', () => {
    expect(describeSchedule('0 9 1 * *')).toBe('0 9 1 * * (crontab, IST)')
    expect(describeSchedule('0 9-17 * * *')).toBe('0 9-17 * * * (crontab, IST)')
    expect(describeSchedule('*/5 * * * mon')).toBe('*/5 * * * mon (crontab, IST)')
  })
})
