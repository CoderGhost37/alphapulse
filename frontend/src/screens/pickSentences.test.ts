import { describe, expect, it } from 'vitest'
import { add, buy, hold, keep, OCTOBER, PORTFOLIO, price, sell, standing, trim } from '../test/picks'
import { cashSentence, countSummary, coverageLine, orderLine, priceSentence, pricesLine, pricesNote, quietNote, sectorSentence, staleHoldingsNote, whySentence } from './pickSentences'

const NOT_SYNCED = { ...PORTFOLIO, holdings_as_of: null }

describe('the price sentence', () => {
  it('gives the month high as the limit when the price is inside the range', () => {
    expect(priceSentence(buy('ICICI Bank'))).toBe('Buy at up to ₹1,438. Last close ₹1,402.')
    expect(priceSentence(add('HDFC Bank'))).toBe('Add at up to ₹1,012. Last close ₹987.')
  })

  it('says to wait when the price is above the range', () => {
    expect(priceSentence(buy('Eternal', { price: price('331.00', '318.90') }))).toBe('Last close ₹331. Wait for ₹318 or lower.')
    expect(priceSentence(buy('Near Co', { price: price('100.80', '100.85') }))).toBe('Buy at up to ₹100.85. Last close ₹100.80.')
    expect(priceSentence(buy('Near Co', { price: price('100.90', '100.85') }))).toBe('Last close ₹100.90. Wait for ₹100.85 or lower.')
  })

  it('gives only the price when no month range is on file', () => {
    expect(priceSentence(buy('Eternal', { price: price('331.00', null) }))).toBe('Last close ₹331.')
  })

  it('says when no price is on file at all', () => {
    expect(priceSentence(buy('Eternal', { price: null }))).toBe('No price on file yet.')
  })

  it('sells and trims at the market', () => {
    expect(priceSentence(sell('Hindustan Unilever'))).toBe('Sell at the market, about ₹2,410.')
    expect(priceSentence(trim('Reliance Industries'))).toBe('Trim at the market, about ₹1,287.')
    expect(priceSentence(sell('Hindustan Unilever', { price: null }))).toBe('Sell at the market. No price on file yet.')
  })

  it('asks nothing of a hold or a keep', () => {
    expect(priceSentence(hold('Infosys'))).toBe('No change needed.')
    expect(priceSentence(keep('TCS'))).toBe('No change needed.')
  })
})

describe('the shares and value cell', () => {
  it('sizes an order in shares and rough rupees', () => {
    expect(orderLine(buy('ICICI Bank'), PORTFOLIO)).toEqual({ lead: '39 shares', note: 'about ₹54,700' })
    expect(orderLine(add('HDFC Bank'), PORTFOLIO)).toEqual({ lead: '43 shares', note: 'about ₹42,400' })
    expect(orderLine(trim('Reliance Industries'), PORTFOLIO)).toEqual({ lead: '84 shares', note: 'about ₹1,08,000' })
    expect(orderLine(sell('Hindustan Unilever'), PORTFOLIO)).toEqual({ lead: 'All 18 shares', note: 'about ₹43,400' })
  })

  it('says why a buy has no share count', () => {
    expect(orderLine(buy('MRF', { sizing: { kind: 'below_one_share' } }), PORTFOLIO)).toEqual({
      lead: 'Less than one share',
      note: 'your target is below one share’s price',
    })
    expect(orderLine(buy('Eternal', { sizing: { kind: 'no_price' } }), PORTFOLIO)).toEqual({ lead: 'No share count', note: 'no price on file yet' })
    expect(orderLine(buy('Eternal', { sizing: { kind: 'no_budget' } }), NOT_SYNCED)).toEqual({
      lead: 'No share count',
      note: 'Groww holdings are not synced yet',
    })
    expect(orderLine(buy('Eternal', { sizing: { kind: 'no_budget' } }), PORTFOLIO)).toEqual({
      lead: 'No share count',
      note: 'none of your holdings has a price yet',
    })
  })

  it('shows what is held for a stock that needs no change', () => {
    expect(orderLine(hold('Infosys'), PORTFOLIO)).toEqual({ lead: 'You hold 16 shares', note: 'about ₹24,200' })
    expect(orderLine(keep('TCS', { held: { quantity: '8', average_price: null, value: null } }), PORTFOLIO)).toEqual({
      lead: 'You hold 8 shares',
      note: 'no price on file yet',
    })
  })
})

describe('the Why paragraph', () => {
  it('gives the rank, the funds and the target for a buy', () => {
    expect(whySentence(buy('ICICI Bank'), OCTOBER)).toBe(
      'Rank 1 in October, 2 in September. 234 schemes hold it. 46 bought more and 31 sold some. Target 10% of your stocks. You hold 0%.',
    )
  })

  it('says when the target is held at the cap', () => {
    expect(whySentence(buy('ICICI Bank', { uncapped_weight_pct: '11.40' }), OCTOBER)).toContain('Target 10% of your stocks, the most any one stock gets.')
    expect(whySentence(buy('Coforge', { target_weight_pct: '3.84', uncapped_weight_pct: '3.85' }), OCTOBER)).toContain('Target 3.84% of your stocks.')
  })

  it('compares the target with what he holds for an add and a trim', () => {
    expect(whySentence(add('HDFC Bank'), OCTOBER)).toBe(
      'Rank 2 in October, 1 in September. 223 schemes hold it. 52 bought more and 33 sold some. Target 10% of your stocks. You hold 3.67%.',
    )
    expect(whySentence(trim('Reliance Industries'), OCTOBER)).toMatch(/Target 6\.2% of your stocks\. You hold 25\.74%\.$/)
  })

  it('says why a held pick needs no change', () => {
    expect(whySentence(hold('Infosys'), OCTOBER)).toMatch(/Target 3\.7% of your stocks\. You hold 3\.72%, close enough to leave as it is\.$/)
    expect(whySentence(hold('Infosys', { why: 'under_one_share' }), OCTOBER)).toMatch(/the gap is smaller than one share\.$/)
    expect(whySentence(hold('Infosys', { why: 'no_price', current_weight_pct: null }), OCTOBER)).toMatch(/With no price on file/)
  })

  it('keeps a stock just off the list, up to the exit rank the API gives', () => {
    expect(whySentence(keep('TCS'), OCTOBER)).toMatch(/^Rank 29 in October, 24 in September\. .* It ranks between 26 and 35, so you keep it and do not add to it\.$/)
  })

  it('sells a stock that fell too far, or that no fund holds', () => {
    expect(whySentence(sell('Hindustan Unilever'), OCTOBER)).toBe(
      'Rank 140 in October, 120 in September. 48 schemes hold it. 4 bought more and 16 sold some. A stock is kept down to rank 35, so your target is 0%. You hold 6.2%.',
    )
    expect(whySentence(sell('Old Co', { standing: null }), OCTOBER)).toBe(
      'None of the 472 schemes read for October 2026 holds it, so your target is 0%. You hold 6.2%.',
    )
    expect(whySentence(sell('No Price Co', { current_weight_pct: null }), OCTOBER)).toMatch(/so your target is 0%\.$/)
  })

  it('says a stock is new to the ranking, and leaves out changes with no month to compare', () => {
    expect(whySentence(buy('Eternal', { standing: standing(7, null) }), OCTOBER)).toMatch(/^Rank 7 in October, not ranked in September\./)
    expect(whySentence(buy('Eternal'), { ...OCTOBER, previous_month: null })).toBe('Rank 1 in October. 234 schemes hold it. Target 10% of your stocks. You hold 0%.')
  })
})

describe('the quiet notes and price notes', () => {
  it('labels each stock that needs no change', () => {
    expect(quietNote(hold('Infosys'))).toBe('On target')
    expect(quietNote(hold('Infosys', { why: 'under_one_share' }))).toBe('Off by less than one share')
    expect(quietNote(keep('TCS'))).toBe('Rank 29')
  })

  it('explains the limit for a buy, or that there is none', () => {
    expect(pricesNote(buy('ICICI Bank'), OCTOBER)).toBe('We use October’s highest trade as your limit because the funds that bought more did so during that month.')
    expect(pricesNote(buy('Eternal', { price: price('331.00', null) }), OCTOBER)).toBe(
      'No October prices are on file for this stock, so there is no price limit yet.',
    )
    expect(pricesNote(sell('Cipla'), OCTOBER)).toBe('The market price may change before you place your order.')
  })
})

describe('the sector sentence', () => {
  it('reads the stage and score plainly', () => {
    expect(sectorSentence({ code: 'FIN', name: 'Financial Services', stage: 'underway', composite: '0.84', run_at: '2026-11-21T18:00:00+05:30' })).toBe(
      'Financial Services has been beating the Nifty 500 for more than 8 weeks. Its score against other sectors is +0.84, where 0 is average.',
    )
    expect(sectorSentence({ code: 'IT', name: 'Information Technology', stage: null, composite: null, run_at: '2026-11-21T18:00:00+05:30' })).toBe(
      'Information Technology has no trend reading yet.',
    )
  })
})

describe('the summary lines', () => {
  it('bolds the counts to act on and adds the rest', () => {
    expect(countSummary({ sell: 15, trim: 1, buy: 19, add: 3, hold: 2, keep: 2 })).toEqual({
      lead: '15 to sell, 1 to trim, 19 to buy, 3 to add',
      rest: ', 2 need no change. Keep 2 more just outside the list.',
    })
    expect(countSummary({ sell: 0, trim: 0, buy: 2, add: 0, hold: 0, keep: 0 })).toEqual({ lead: '2 to buy', rest: '.' })
    expect(countSummary({ sell: 0, trim: 0, buy: 0, add: 0, hold: 1, keep: 0 })).toEqual({
      lead: null,
      rest: 'Nothing to buy or sell this month. 1 needs no change.',
    })
  })

  it('states the month and its coverage', () => {
    expect(coverageLine(OCTOBER)).toBe('October 2026 list from 472 of 480 fund schemes.')
  })

  it('warns when Groww last confirmed the holdings more than three days ago', () => {
    expect(staleHoldingsNote('2026-11-24T09:00:00+05:30', '2026-11-23')).toBeNull()
    expect(staleHoldingsNote('2026-11-24T09:00:00+05:30', null)).toBeNull()
    expect(staleHoldingsNote('2026-11-24T09:00:00+05:30', '2026-11-19')).toBe(
      'Groww last confirmed your holdings on 19 Nov 2026. The share counts below may be out of date.',
    )
  })

  it('says what the sells free and the buys cost, and the gap between them', () => {
    expect(cashSentence([sell('Hindustan Unilever'), buy('ICICI Bank')])).toMatch(
      /^Selling and trimming frees about ₹43,400\. Buying and adding costs about ₹[\d,]+, (so the full list needs about ₹[\d,]+ of new money|which leaves about ₹[\d,]+ unspent)\.$/,
    )
    expect(cashSentence([keep('TCS')])).toBeNull()
  })

  it('dates the prices by the newest close behind any action', () => {
    expect(pricesLine([buy('ICICI Bank'), sell('Cipla')])).toBe('Prices are closing prices from 21 Nov 2026.')
    expect(pricesLine([buy('No Price Co', { price: null })])).toBeNull()
  })
})
