// @vitest-environment node
import { describe, expect, it } from 'vitest'
import type { Feed, LiveQuote } from '../api/live'
import { feed } from '../test/eventSource'
import { basisOf, oneDay, sameBasis, shownLabel, shownPrice, type StoredClose } from './shownPrice'

const STORED: StoredClose = { close: '1363.00000000', day: '2026-11-20' }

function quote(overrides: Partial<LiveQuote> = {}): LiveQuote {
  return { price: '1380.50', previous_close: '1363.00', traded_at: '2026-11-23T10:00:00+05:30', quantity: 5, circuit: null, ...overrides }
}

function label(stored: StoredClose | null, q: LiveQuote | null, f: Feed | null): string | null {
  const shown = shownPrice(stored, q, f)
  return shown && `${shown.price} ${shownLabel(shown)}`
}

describe('shownPrice', () => {
  it('shows the stored close when there is no quote, or the quote is from that session or before', () => {
    expect(label(STORED, null, feed('live'))).toBe('1363.00000000 Close of 20 Nov 2026')
    expect(label(STORED, quote({ traded_at: '2026-11-20T15:29:58+05:30' }), feed('live'))).toBe('1363.00000000 Close of 20 Nov 2026')
    expect(label(STORED, quote({ traded_at: null }), feed('live'))).toBe('1363.00000000 Close of 20 Nov 2026')
  })

  it('shows a newer trade as live while the feed is live', () => {
    expect(label(STORED, quote(), feed('live'))).toBe('1380.50 Live · 10:00:00 IST')
  })

  it('judges the trade day in IST, not UTC', () => {
    expect(label(STORED, quote({ traded_at: '2026-11-22T20:00:00Z' }), feed('live'))).toBe('1380.50 Live · 01:30:00 IST')
  })

  it('marks a cached trade from an earlier session stale even if the feed is live', () => {
    expect(shownPrice(null, quote({ traded_at: '2026-11-20T15:00:00+05:30' }), feed('live'))?.kind).toBe('last')
  })

  it('marks a newer trade stale since the last frame when the feed stops inside its window', () => {
    expect(label(STORED, quote(), feed('backoff'))).toBe('1380.50 Last trade 10:00:00 IST · stale since 11:02:13 IST')
    expect(label(STORED, quote(), feed('not_running', null))).toBe('1380.50 Last trade 10:00:00 IST · feed not live')
  })

  it('shows the last trade without a stale mark outside the window or while the feed is unknown', () => {
    expect(label(STORED, quote(), feed('idle'))).toBe('1380.50 Last trade 10:00:00 IST')
    expect(label(STORED, quote(), null)).toBe('1380.50 Last trade 10:00:00 IST')
  })

  it('shows a trade for a name with no stored close, and nothing without either', () => {
    expect(label(null, quote(), feed('live'))).toBe('1380.50 Live · 10:00:00 IST')
    expect(label(null, null, feed('live'))).toBeNull()
  })
})

describe('basisOf', () => {
  it.each([
    ['1363.00', '1363.00000000', 'same'],
    ['1369.81', '1363.00000000', 'same'],
    ['1369.82', '1363.00000000', 'moved'],
    ['681.50', '1363.00000000', 'moved'],
    [null, '1363.00000000', 'unknown'],
    ['0', '1363.00000000', 'unknown'],
    ['1363.00', '0', 'unknown'],
  ] as const)('of a previous close of %s against a stored %s is %s', (previous_close, close, basis) => {
    expect(basisOf(quote({ previous_close }), close)).toBe(basis)
    expect(sameBasis(quote({ previous_close }), close)).toBe(basis === 'same')
  })

  it('is unknown without a quote', () => {
    expect(basisOf(undefined, '1363.00')).toBe('unknown')
  })
})

describe('oneDay', () => {
  const stored = { percent: '0.4512', reason: null }

  it('keeps the stored change with the stored close', () => {
    expect(oneDay(shownPrice(STORED, null, feed('live'))!, stored)).toBe(stored)
  })

  it("takes a trade's change from the quote's own previous close", () => {
    expect(oneDay(shownPrice(STORED, quote(), feed('live'))!, stored)).toEqual({ percent: '1.28', reason: null })
  })

  it('says why a trade has no change when the quote has no previous close', () => {
    expect(oneDay(shownPrice(STORED, quote({ previous_close: null }), feed('live'))!, stored)).toEqual({
      percent: null,
      reason: "The feed's quote has no previous close.",
    })
  })
})
