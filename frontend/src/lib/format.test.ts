// @vitest-environment node
import { describe, expect, it } from 'vitest'
import {
  changeBetween,
  formatAsOf,
  formatBytes,
  formatCrore,
  formatDuration,
  formatInr,
  formatIstClock,
  formatIstDate,
  formatIstDateTime,
  formatIstHours,
  formatIstMonth,
  formatIstTime,
  formatIstWeekdayDate,
  formatPercent,
  formatPoints,
  formatNav,
  formatQuantity,
  formatScore,
  formatUsd,
  formatExact,
  formatRate,
  formatRatio,
  formatZ,
  signOfDecimal,
  formatAboutInr,
  formatIstDayMonth,
  formatMonthName,
  formatMonthsRunning,
  formatRupees,
  formatShare,
  formatShares,
} from './format'

describe('formatInr', () => {
  it('groups digits the Indian way', () => {
    expect(formatInr('1234567.89')).toBe('₹12,34,567.89')
    expect(formatInr('12340.5')).toBe('₹12,340.50')
    expect(formatInr('999')).toBe('₹999.00')
    expect(formatInr('100000')).toBe('₹1,00,000.00')
    expect(formatInr('123456789012')).toBe('₹1,23,45,67,89,012.00')
  })

  it('shows negatives with a real minus sign and never a plain hyphen', () => {
    expect(formatInr('-830')).toBe('−₹830.00')
    expect(formatInr('-1234567.891')).toBe('−₹12,34,567.89')
  })

  it('adds a plus on request and only for gains', () => {
    expect(formatInr('1240.5', { signed: true })).toBe('+₹1,240.50')
    expect(formatInr('-830', { signed: true })).toBe('−₹830.00')
    expect(formatInr('0', { signed: true })).toBe('₹0.00')
  })

  it('does not show a minus on a value that rounds to zero', () => {
    expect(formatInr('-0.004')).toBe('₹0.00')
  })

  it('keeps every digit of a value a float cannot hold', () => {
    expect(Number('9007199254740993')).toBe(9007199254740992)
    expect(formatInr('9007199254740993.01')).toBe('₹9,00,71,99,25,47,40,993.01')
    expect(formatInr('0.1')).toBe('₹0.10')
  })

  it('rounds half up to the paisa on the decimal string', () => {
    expect(formatInr('1.005')).toBe('₹1.01')
    expect(formatInr('2.675')).toBe('₹2.68')
  })

  it('uses lakh and crore only when compact', () => {
    expect(formatInr('12500000', { compact: true })).toBe('₹1.25 Cr')
    expect(formatInr('4520000', { compact: true })).toBe('₹45.20 L')
    expect(formatInr('99999.99', { compact: true })).toBe('₹99,999.99')
    expect(formatInr('-4520000', { compact: true })).toBe('−₹45.20 L')
    expect(formatInr('4520000')).toBe('₹45,20,000.00')
  })

  it('shows a dash for a missing value and rejects a malformed one', () => {
    expect(formatInr(null)).toBe('–')
    expect(formatInr(undefined)).toBe('–')
    expect(() => formatInr('12,34')).toThrow(TypeError)
    expect(() => formatInr('1e5')).toThrow(TypeError)
    expect(() => formatInr('')).toThrow(TypeError)
  })
})

describe('formatCrore', () => {
  it('shows crore of rupees with Indian grouping to two places', () => {
    expect(formatCrore('106346.15475678749')).toBe('₹1,06,346.15 Cr')
    expect(formatCrore('1873286.7750478899')).toBe('₹18,73,286.78 Cr')
    expect(formatCrore('33441.936679180493')).toBe('₹33,441.94 Cr')
  })

  it('keeps every digit of a value a float cannot hold', () => {
    expect(formatCrore('12345678901234.123456789012345678901234')).toBe('₹1,23,45,67,89,01,234.12 Cr')
    expect(formatCrore('9007199254740993.005')).toBe('₹9,00,71,99,25,47,40,993.01 Cr')
  })

  it('never shows a positive amount as zero', () => {
    expect(formatCrore('0.00049799999999999996')).toBe('<₹0.01 Cr')
    expect(formatCrore('0.005')).toBe('₹0.01 Cr')
    expect(formatCrore('0.024500000000000001')).toBe('₹0.02 Cr')
  })

  it('signs a net amount when asked', () => {
    expect(formatCrore('10308.42', { signed: true })).toBe('+₹10,308.42 Cr')
    expect(formatCrore('-4859.8', { signed: true })).toBe('−₹4,859.80 Cr')
    expect(formatCrore('-4859.8')).toBe('−₹4,859.80 Cr')
  })

  it('shows a dash for a missing value and rejects a malformed one', () => {
    expect(formatCrore(null)).toBe('–')
    expect(() => formatCrore('4.98E-4')).toThrow(TypeError)
  })
})

describe('formatNav', () => {
  it('keeps every digit AMFI sent, with Indian grouping', () => {
    expect(formatNav('358.31808')).toBe('₹358.31808')
    expect(formatNav('123456.1')).toBe('₹1,23,456.1')
    expect(formatNav(null)).toBe('–')
  })
})

describe('formatQuantity', () => {
  it('keeps the precision the API sent', () => {
    expect(formatQuantity('1234.5678')).toBe('1,234.5678')
    expect(formatQuantity('250')).toBe('250')
    expect(formatQuantity('1234567.100')).toBe('12,34,567.100')
  })

  it('rounds only when asked', () => {
    expect(formatQuantity('1234.56789', { decimals: 3 })).toBe('1,234.568')
    expect(formatQuantity('10', { decimals: 3 })).toBe('10.000')
  })

  it('handles negatives', () => {
    expect(formatQuantity('-1500.25')).toBe('−1,500.25')
  })
})

describe('formatPercent', () => {
  it('takes percent units and shows two places by default', () => {
    expect(formatPercent('1.2399')).toBe('1.24%')
    expect(formatPercent('-0.8')).toBe('−0.80%')
  })

  it('signs gains on request and supports one-place weights', () => {
    expect(formatPercent('1.24', { signed: true })).toBe('+1.24%')
    expect(formatPercent('12.54', { decimals: 1 })).toBe('12.5%')
    expect(formatPercent('0.00', { signed: true })).toBe('0.00%')
    expect(formatPercent(null)).toBe('–')
  })
})

describe('signOfDecimal', () => {
  it('judges the sign after rounding to the displayed places', () => {
    expect(signOfDecimal('12.30')).toBe('up')
    expect(signOfDecimal('-0.01')).toBe('down')
    expect(signOfDecimal('-0.004')).toBe('flat')
    expect(signOfDecimal('0')).toBe('flat')
  })
})

describe('changeBetween', () => {
  it('keeps every digit of the difference and rounds the percent to 2 places', () => {
    expect(changeBetween('9.19', '7.56666179284244')).toEqual({ diff: '-1.62333820715756', percent: '-17.66' })
    expect(changeBetween('90', '96.1234')).toEqual({ diff: '6.1234', percent: '6.80' })
    expect(changeBetween('0.0000001', '0.0000002')).toEqual({ diff: '0.0000001', percent: '100.00' })
  })

  it('has no percent from zero', () => {
    expect(changeBetween('0', '5')).toEqual({ diff: '5', percent: null })
  })
})

describe('IST dates and times', () => {
  it('converts a UTC instant to IST', () => {
    expect(formatIstTime('2026-11-15T09:59:58Z')).toBe('15:29:58 IST')
    expect(formatIstDateTime('2026-11-15T09:59:58Z')).toBe('15 Nov 2026, 15:29 IST')
    expect(formatIstClock('2026-11-15T15:30:00+05:30')).toBe('15:30 IST')
  })

  it('rolls the IST calendar date forward across midnight', () => {
    expect(formatIstDate('2026-11-14T20:00:00Z')).toBe('15 Nov 2026')
    expect(formatIstDateTime('2026-12-31T19:00:00Z')).toBe('1 Jan 2027, 00:30 IST')
  })

  it('shows a market date as written, with no timezone shift', () => {
    expect(formatIstDate('2026-11-14')).toBe('14 Nov 2026')
    expect(formatIstDate('2026-01-05')).toBe('5 Jan 2026')
  })

  it('stamps an as-of value with a time only when it has one', () => {
    expect(formatAsOf('2026-11-14')).toBe('14 Nov 2026')
    expect(formatAsOf('2026-11-15T09:59:58Z')).toBe('15 Nov 2026, 15:29 IST')
  })

  it('accepts epoch milliseconds, as query caches report them', () => {
    expect(formatIstTime(Date.UTC(2026, 10, 15, 9, 59, 58))).toBe('15:29:58 IST')
  })

  it('honours an offset in the input', () => {
    expect(formatIstTime('2026-11-15T15:29:58+05:30')).toBe('15:29:58 IST')
  })

  it('shows a dash for missing input and rejects garbage', () => {
    expect(formatIstTime(null)).toBe('–')
    expect(() => formatIstDateTime('yesterday')).toThrow(TypeError)
  })
})

describe('formatScore', () => {
  it('signs every non-zero score and keeps halves', () => {
    expect(formatScore('2')).toBe('+2')
    expect(formatScore('-0.5')).toBe('−0.5')
    expect(formatScore('0')).toBe('0')
    expect(formatScore('1.0')).toBe('+1')
    expect(formatScore(null)).toBe('–')
  })
})

describe('formatUsd', () => {
  it('keeps every place sent and shows at least cents', () => {
    expect(formatUsd('10')).toBe('US$10.00')
    expect(formatUsd('2.5')).toBe('US$2.50')
    expect(formatUsd('0.0077')).toBe('US$0.0077')
    expect(formatUsd(null)).toBe('–')
  })
})

describe('formatPoints', () => {
  it('signs every non-zero difference and rounds half up to two places', () => {
    expect(formatPoints('1.4977')).toBe('+1.50 pp')
    expect(formatPoints('-3.5843')).toBe('−3.58 pp')
    expect(formatPoints('-0.0040')).toBe('0.00 pp')
    expect(formatPoints('0.0050')).toBe('+0.01 pp')
    expect(formatPoints(null)).toBe('–')
  })
})

describe('formatZ', () => {
  it('always signs a Z-score and rounds it', () => {
    expect(formatZ('3.0000')).toBe('+3.00')
    expect(formatZ('-1.1242')).toBe('−1.12')
    expect(formatZ('-0.0040')).toBe('0.00')
    expect(formatZ('1.5738', 4)).toBe('+1.5738')
    expect(formatZ(null)).toBe('–')
  })
})

describe('formatRatio', () => {
  it('shows a ratio unsigned to four places', () => {
    expect(formatRatio('1.0653')).toBe('1.0653')
    expect(formatRatio('0.9')).toBe('0.9000')
    expect(formatRatio('13.00005')).toBe('13.0001')
    expect(formatRatio(null)).toBe('–')
  })
})

describe('formatExact', () => {
  it('keeps every significant place and drops padding', () => {
    expect(formatExact('1.044428333333')).toBe('1.044428333333')
    expect(formatExact('0.750000000000')).toBe('0.75')
    expect(formatExact('-3.0000')).toBe('−3')
    expect(formatExact('2.50')).toBe('2.5')
  })
})

describe('formatRate', () => {
  it('shows a rate as stated, with a percent sign', () => {
    expect(formatRate('12.5')).toBe('12.5%')
    expect(formatRate('20.000')).toBe('20%')
    expect(formatRate(null)).toBe('–')
  })
})

describe('formatIstWeekdayDate', () => {
  it('names the weekday of a market date without shifting it', () => {
    expect(formatIstWeekdayDate('2026-02-01')).toBe('Sun 1 Feb 2026')
    expect(formatIstWeekdayDate('2026-11-20')).toBe('Fri 20 Nov 2026')
  })
})

describe('formatIstMonth', () => {
  it('names the month and year of a market date', () => {
    expect(formatIstMonth('2004-01-30')).toBe('Jan 2004')
    expect(formatIstMonth('2026-07-31')).toBe('Jul 2026')
  })
})

describe('formatIstHours', () => {
  it('shows a session from its opening to its close in IST', () => {
    expect(formatIstHours('2026-11-08T12:30:00Z', '2026-11-08T13:30:00Z')).toBe('18:00 to 19:00 IST')
  })
})

describe('formatDuration', () => {
  it('keeps a tenth of a second for short runs and whole units for long ones', () => {
    expect(formatDuration(0.42)).toBe('0.4 s')
    expect(formatDuration(42.4)).toBe('42 s')
    expect(formatDuration(206)).toBe('3 min 26 s')
    expect(formatDuration(7500)).toBe('2 h 5 min')
    expect(formatDuration(43_200)).toBe('12 h')
    expect(formatDuration(518_400)).toBe('6 days')
    expect(formatDuration(null)).toBe('–')
  })
})

describe('formatBytes', () => {
  it('uses decimal units', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(32765)).toBe('32.8 KB')
    expect(formatBytes(1913649)).toBe('1.9 MB')
  })
})

describe('formatIstMonth', () => {
  it('names the month of a date as is, without shifting it', () => {
    expect(formatIstMonth('2026-03-01')).toBe('Mar 2026')
    expect(formatIstMonth('2025-12-31')).toBe('Dec 2025')
    expect(formatIstMonth(null)).toBe('–')
    expect(() => formatIstMonth('2026-03-01T00:00:00Z')).toThrow(TypeError)
  })
})

describe('formatRupees', () => {
  it('shows whole rupees with Indian grouping', () => {
    expect(formatRupees('1402.35')).toBe('₹1,402')
    expect(formatRupees('700000.0000')).toBe('₹7,00,000')
    expect(formatRupees('331.5')).toBe('₹332')
  })

  it('rounds a limit down so it never shows above the real one', () => {
    expect(formatRupees('1438.99', { round: 'down' })).toBe('₹1,438')
  })

  it('shows a dash for a missing value', () => {
    expect(formatRupees(null)).toBe('–')
  })
})

describe('formatAboutInr', () => {
  it('rounds an order to three significant figures', () => {
    expect(formatAboutInr('56012.4000')).toBe('₹56,000')
    expect(formatAboutInr('43350')).toBe('₹43,400')
    expect(formatAboutInr('108123.55')).toBe('₹1,08,000')
    expect(formatAboutInr('412.60')).toBe('₹413')
  })
})

describe('formatShare', () => {
  it('drops padding and keeps two places at most', () => {
    expect(formatShare('10.00')).toBe('10%')
    expect(formatShare('6.20')).toBe('6.2%')
    expect(formatShare('3.2449')).toBe('3.24%')
    expect(formatShare('0')).toBe('0%')
  })
})

describe('formatShares', () => {
  it('counts shares with grouping and the right noun', () => {
    expect(formatShares(1)).toBe('1 share')
    expect(formatShares(39)).toBe('39 shares')
    expect(formatShares('1250.000000')).toBe('1,250 shares')
    expect(formatShares('2.5')).toBe('2.5 shares')
  })
})

describe('formatMonthsRunning', () => {
  it('says at least when the run may be longer, and a dash when there is none', () => {
    expect(formatMonthsRunning({ months: 3, may_be_longer: false })).toBe('3')
    expect(formatMonthsRunning({ months: 2, may_be_longer: true })).toBe('At least 2')
    expect(formatMonthsRunning(null)).toBe('–')
  })
})

describe('formatMonthName', () => {
  it('names a disclosed month with or without its year', () => {
    expect(formatMonthName('2026-10')).toBe('October 2026')
    expect(formatMonthName('2026-09', { year: false })).toBe('September')
    expect(() => formatMonthName('2026-13')).toThrow(TypeError)
  })
})

describe('formatIstDayMonth', () => {
  it('shows the IST day and short month', () => {
    expect(formatIstDayMonth('2026-11-18T20:00:00Z')).toBe('19 Nov')
  })
})
