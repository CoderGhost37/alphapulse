// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { add, buy, buyStep, hold, keep, OCTOBER, plan, PORTFOLIO, price, sell, standing, step, trim } from '../test/picks'
import type { PlanRebuildRefused } from '../api/picks'
import {
  builtWithLine,
  cashAfterLine,
  cashLine,
  cashNote,
  cashSentence,
  costLines,
  extraZeroCheck,
  lateSplitNote,
  readCash,
  rebuildRefusedNote,
  shareBarTitle,
  coverageLine,
  driftLine,
  gainLine,
  growwDetail,
  growwNote,
  holdingsAgeLine,
  listSize,
  longTermLine,
  matchSentence,
  ordinal,
  planPriceLine,
  pricesLine,
  pricesNote,
  quietNote,
  rowReason,
  rowTaxNote,
  sectorSentence,
  sizeLine,
  skipSentence,
  staleHoldingsNote,
  stalePlanNote,
  stepSentence,
  taxLines,
  trackingSentence,
  waitingNote,
  whyLines,
} from './pickSentences'

const NOT_SYNCED = { ...PORTFOLIO, holdings_as_of: null }
const TWO_SALES = [sell('Cipla', { step: step() }), trim('Reliance Industries', { step: step() })]
const NO_TRADES = sell('HDFC Life', { step: step({ short_gain: null, tax_refused: 'No trades in HDFCLIFE are on file.', tax_refused_kind: 'trades' }) })
const NO_STT = sell('Tata Steel', {
  step: step({ short_gain: null, tax_refused: 'The lot bought on 2 Jan 2018 has no STT paid on its purchase.', tax_refused_kind: 'lot' }),
})

describe('ordinals and the list size', () => {
  it('names a place in plain words', () => {
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 35, 112, 212].map(ordinal)).toEqual(['1st', '2nd', '3rd', '4th', '11th', '12th', '13th', '21st', '22nd', '35th', '112th', '212th'])
  })

  it('counts the list from the picks, which buy, add, trim or hold', () => {
    expect(listSize({ sell: 4, trim: 1, buy: 19, add: 3, hold: 2, keep: 2 })).toBe(25)
  })
})

describe('the step sentence', () => {
  it('sizes each step at the plan’s price when there is a plan', () => {
    expect(stepSentence(sell('Hindustan Unilever', { step: step({ plan_price: '2401.40' }) }))).toBe('Sell all 18 shares at the market, about ₹2,401 each.')
    expect(stepSentence(trim('Reliance Industries'))).toBe('Sell 84 shares at the market, about ₹1,287 each.')
    expect(stepSentence(buy('ICICI Bank', { step: buyStep() }))).toBe('Buy 39 shares at the market, about ₹1,402 each.')
    expect(stepSentence(add('HDFC Bank'))).toBe('Buy 43 more shares at the market, about ₹987 each.')
  })

  it('says when a buy has nothing to place', () => {
    expect(stepSentence(buy('MRF', { sizing: { kind: 'below_one_share' } }))).toBe('Nothing to buy. One share costs more than this stock’s share of your money.')
    expect(stepSentence(hold('Infosys'))).toBe('Nothing to do with this stock in this plan.')
  })

  it('leads a done step with its status and what the plan said', () => {
    expect(stepSentence(buy('ICICI Bank', { step: buyStep({ placed_at: '2026-11-25T10:00:00+05:30' }) }))).toBe('Done. The plan was to buy 39 shares.')
    expect(stepSentence(sell('Cipla', { step: step({ groww_done: true, groww_quantity: '0' }) }))).toBe('Done. The plan was to sell all 18 shares.')
    expect(sizeLine(add('HDFC Bank', { step: buyStep({ groww_done: true }) }), PORTFOLIO)).toEqual({ lead: 'Done', note: 'The plan was to buy 43 more shares.' })
  })

  it('leads a step Groww shows part done with what is left', () => {
    const partly = buy('ICICI Bank', {
      sizing: { kind: 'shares', shares: 100, amount: '140200.0000' },
      step: buyStep({ expected_quantity: '100.000000', groww_quantity: '60.000000', groww_differs: true, shares_left: '40.000000' }),
    })
    expect(sizeLine(partly, PORTFOLIO)).toEqual({ lead: '40 more shares to buy', note: 'Groww shows 60 of the 100 shares the plan aims for.' })
    expect(stepSentence(partly)).toBe('40 more shares to buy. Groww shows 60 of the 100 shares the plan aims for.')
    expect(growwNote(partly.step)).toBeNull()
    const trimmed = trim('Reliance Industries', { step: step({ expected_quantity: '56.000000', groww_quantity: '100.000000', groww_differs: true, shares_left: '44.000000' }) })
    expect(sizeLine(trimmed, PORTFOLIO)).toEqual({ lead: '44 more shares to sell', note: 'Groww shows 100 shares. The plan aims for 56 shares.' })
  })

  it('leads a step with a split since its price with the warning, and its count only as what the plan said', () => {
    const split = add('HDFC Bank', { shares: 50, step: buyStep({ split_since: '2026-12-02', groww_differs: true, groww_quantity: '200.000000' }) })
    expect(sizeLine(split, PORTFOLIO)).toEqual({
      lead: 'A split or bonus on 2 Dec 2026 changed the share count. Check this step before you place it.',
      note: 'The plan said to buy 50 more shares, counted before the change.',
    })
    expect(stepSentence(split)).toBe(
      'A split or bonus on 2 Dec 2026 changed the share count. Check this step before you place it. The plan said to buy 50 more shares, counted before the change.',
    )
    expect(growwNote(split.step)).toBeNull()
  })

  it('says a ticked step’s Groww count that differs either way, even when Groww counts it done', () => {
    const over = buyStep({ placed_at: '2026-11-25T10:00:00+05:30', expected_quantity: '100.000000', groww_quantity: '120.000000', groww_done: true })
    expect(growwNote(over)).toBe('You ticked this step. Groww shows 120 shares, and the plan aims for 100.')
    expect(growwDetail(over)).toEqual(['You ticked this step. Groww shows 120 shares, and the plan aims for 100.'])
  })

  it('names Groww’s count for a full sale whose count moved up, with the plan’s rupees for its own count', () => {
    const more = sell('Hindustan Unilever', { step: step({ groww_quantity: '130.000000', groww_differs: true }) })
    expect(sizeLine(more, PORTFOLIO)).toEqual({
      lead: 'Sell all your shares',
      note: 'Groww shows 130, and the plan counted 18. About ₹43,400 for the 18 the plan counted.',
    })
    expect(stepSentence(more)).toBe('Sell all your shares. Groww shows 130, and the plan counted 18. About ₹43,400 for the 18 the plan counted.')
    expect(skipSentence(more)).toBe('If you stop here, you keep 130 shares.')
  })

  it('says what Groww shows of a ticked step that Groww does not show done', () => {
    const ticked = buyStep({ placed_at: '2026-11-25T10:00:00+05:30', expected_quantity: '100.000000', groww_quantity: '60.000000', groww_differs: true, shares_left: '40.000000' })
    expect(growwNote(ticked)).toBe('You ticked this step. Groww shows 60 shares, and the plan aims for 100.')
    expect(growwDetail(ticked)).toEqual(['You ticked this step. Groww shows 60 shares, and the plan aims for 100.'])
    expect(growwNote(buyStep({ placed_at: '2026-11-25T10:00:00+05:30', expected_quantity: '39.000000', groww_quantity: '39.000000', groww_done: true }))).toBe(
      'Groww shows this step done.',
    )
  })

  it('gives the plan’s price and its day, and the last close when it has moved', () => {
    expect(planPriceLine(step())).toBe('The plan priced it at ₹2,410, the close on 24 Nov 2026.')
    expect(planPriceLine(null)).toBeNull()
    expect(driftLine(sell('Cipla', { price: price('2617.00', null), step: step({ drift_pct: '8.59' }) }))).toBe('₹2,617 at the last close, 8.6% above the plan’s price.')
    expect(driftLine(sell('Cipla', { step: step({ drift_pct: '-2.04' }) }))).toBe('₹2,410 at the last close, 2% below the plan’s price.')
    expect(driftLine(sell('Cipla', { step: step({ drift_pct: '0.03' }) }))).toBeNull()
  })

  it('says what skipping a step leaves', () => {
    expect(skipSentence(sell('Hindustan Unilever'))).toBe('If you skip this step, you keep your 18 shares.')
    expect(skipSentence(trim('Reliance Industries'))).toBe('If you skip this step, you keep your 140 shares.')
    expect(skipSentence(buy('ICICI Bank'))).toBe('If you skip this step, you do not buy it.')
    expect(skipSentence(keep('TCS'))).toBeNull()
  })

  it('leads a step whose Groww count moved the wrong way with a check, and what the plan said', () => {
    const wrong = trim('Reliance Industries', {
      shares: 20,
      held: { quantity: '100', average_price: null, value: null },
      step: step({ expected_quantity: '80.000000', groww_quantity: '130.000000', groww_differs: true }),
    })
    expect(sizeLine(wrong, PORTFOLIO)).toEqual({ lead: 'Check this step. Groww shows 130 shares, and the plan counted 100.', note: 'The plan said to sell 20 shares.' })
    expect(stepSentence(wrong)).toBe('Check this step. Groww shows 130 shares, and the plan counted 100. The plan said to sell 20 shares.')
  })

  it('gives a step with nothing to place its old skip sentence when Groww’s count changed', () => {
    const changed = step({ can_tick: false, charges: null, short_gain: null, groww_differs: true, groww_quantity: '20.000000' })
    expect(skipSentence(hold('Infosys', { step: changed }))).toBeNull()
    expect(skipSentence(buy('MRF', { sizing: { kind: 'below_one_share' }, step: changed }))).toBeNull()
  })

  it('gives no skip sentence while a split since the plan is not done', () => {
    expect(skipSentence(trim('Reliance Industries', { step: step({ split_since: '2026-12-02', groww_differs: true, groww_quantity: '280.000000' }) }))).toBeNull()
  })

  it('fits the skip sentence to a done or part done step', () => {
    expect(skipSentence(buy('ICICI Bank', { step: buyStep({ placed_at: '2026-11-25T10:00:00+05:30' }) }))).toBeNull()
    expect(skipSentence(sell('Cipla', { step: step({ groww_done: true, groww_quantity: '0' }) }))).toBeNull()
    expect(skipSentence(trim('Reliance Industries', { step: step({ expected_quantity: '56.000000', groww_quantity: '100.000000', groww_differs: true, shares_left: '44.000000' }) }))).toBe(
      'If you stop here, you keep 100 shares.',
    )
  })
})

describe('the size on a row', () => {
  it('sizes a step in shares and rough rupees', () => {
    expect(sizeLine(buy('ICICI Bank'), PORTFOLIO)).toEqual({ lead: 'Buy 39 shares', note: 'about ₹54,700' })
    expect(sizeLine(add('HDFC Bank'), PORTFOLIO)).toEqual({ lead: 'Buy 43 more shares', note: 'about ₹42,400' })
    expect(sizeLine(trim('Reliance Industries'), PORTFOLIO)).toEqual({ lead: 'Sell 84 shares', note: 'about ₹1,08,000' })
    expect(sizeLine(sell('Hindustan Unilever'), PORTFOLIO)).toEqual({ lead: 'Sell all 18 shares', note: 'about ₹43,400' })
  })

  it('says why a buy has no share count', () => {
    expect(sizeLine(buy('MRF', { sizing: { kind: 'below_one_share' } }), PORTFOLIO)).toEqual({
      lead: 'Cannot buy',
      note: 'One share costs more than this stock’s share of your money.',
    })
    expect(sizeLine(buy('Eternal', { sizing: { kind: 'no_price' } }), PORTFOLIO)).toEqual({ lead: 'No share count', note: 'No price is on file yet.' })
    expect(sizeLine(buy('Eternal', { sizing: { kind: 'no_budget' } }), NOT_SYNCED).note).toBe('Groww holdings are not synced yet.')
    expect(sizeLine(buy('Eternal', { sizing: { kind: 'no_budget' } }), PORTFOLIO).note).toBe('None of your holdings has a price yet.')
  })

  it('shows what is held for a stock with nothing to do', () => {
    expect(sizeLine(hold('Infosys'), PORTFOLIO)).toEqual({ lead: 'You hold 16 shares', note: 'about ₹24,200' })
    expect(sizeLine(keep('TCS', { held: { quantity: '8', average_price: null, value: null } }), PORTFOLIO)).toEqual({
      lead: 'You hold 8 shares',
      note: 'no price on file yet',
    })
  })
})

describe('the reasons', () => {
  it('states his holding as it was when a stored plan was built', () => {
    expect(rowReason(buy('ICICI Bank', { step: buyStep() }), OCTOBER, 25)).toBe('It is the 1st most held stock on the fund list. You held none when the plan was built.')
    expect(rowReason(add('HDFC Bank', { step: buyStep() }), OCTOBER, 25)).toBe(
      'It is the 2nd most held stock, and you held less than its target share when the plan was built.',
    )
    expect(whyLines(trim('Reliance Industries', { step: step() }), OCTOBER, 25)).toContain(
      'Its target is 6.2% of your stock money. You held 25.74% of your stock money when the plan was built.',
    )
    expect(whyLines(sell('Old Co', { standing: null, step: step() }), OCTOBER, 25)).toContain(
      'Its target is 0%. You held 6.2% of your stocks when the plan was built.',
    )
    expect(whyLines(hold('Infosys', { step: step({ can_tick: false }) }), OCTOBER, 25)).toContain(
      'Its target is 3.7% of your stock money. You held 3.72% when the plan was built, close enough to leave as it is.',
    )
  })

  it('gives each row one plain reason, never a bare rank', () => {
    expect(rowReason(buy('Eternal', { standing: standing(7, 31) }), OCTOBER, 25)).toBe('It joined the fund list in October, as the 7th most held stock. You hold none.')
    expect(rowReason(buy('ICICI Bank'), OCTOBER, 25)).toBe('It is the 1st most held stock on the fund list. You hold none.')
    expect(rowReason(add('HDFC Bank'), OCTOBER, 25)).toBe('It is the 2nd most held stock, and you hold less than its target share.')
    expect(rowReason(trim('Reliance Industries'), OCTOBER, 25)).toBe('It is the 4th most held stock, but it takes more of your stock money than its target share.')
    expect(rowReason(sell('Hindustan Unilever'), OCTOBER, 25)).toBe('It is now the 140th most held stock. A stock is kept down to the 35th.')
    expect(rowReason(sell('Old Co', { standing: null }), OCTOBER, 25)).toBe('No scheme we read holds it now.')
  })

  it('says a buy joined the list, and why, in the dialog', () => {
    expect(whyLines(buy('Eternal', { standing: standing(7, 31), industry: 'Retailing' }), OCTOBER, 25)).toEqual([
      'It joined the fund list in October. 31st most held in September, 7th in October.',
      '234 of the 472 schemes read hold it.',
      '46 schemes bought more in October and 31 sold some.',
      'Its target is 10% of your stock money. You hold none.',
      'The fund files list it under Retailing.',
    ])
    expect(whyLines(buy('Eternal', { standing: standing(7, null) }), OCTOBER, 25)[0]).toBe(
      'It joined the fund list in October. No scheme we read held it in September. It is the 7th most held in October.',
    )
  })

  it('says a sell no scheme holds has a target of nothing', () => {
    expect(whyLines(sell('Old Co', { standing: null }), OCTOBER, 25)).toEqual([
      'No scheme we read holds it. None of the 472 schemes read for October 2026 has it.',
      'Its target is 0%. You hold 6.2%.',
    ])
    expect(whyLines(sell('Hindustan Unilever'), OCTOBER, 25)).toContain('It is the 140th most held stock. A stock is kept down to the 35th.')
  })

  it('leaves out changes with no month to compare', () => {
    expect(whyLines(buy('ICICI Bank'), { ...OCTOBER, previous_month: null }, 25)).toEqual(['234 of the 472 schemes read hold it.', 'Its target is 10% of your stock money. You hold none.'])
  })

  it('compares the target with what he holds, and says when the cap held it down', () => {
    expect(whyLines(trim('Reliance Industries'), OCTOBER, 25)).toContain('Its target is 6.2% of your stock money. You hold 25.74%.')
    expect(whyLines(buy('ICICI Bank', { uncapped_weight_pct: '11.40' }), OCTOBER, 25)).toContain('Its target is 10% of your stock money, the most any one stock gets. You hold none.')
    expect(whyLines(hold('Infosys'), OCTOBER, 25)).toContain('Its target is 3.7% of your stock money. You hold 3.72%, close enough to leave as it is.')
  })

  it('keeps a stock just off the list, up to the exit rank the API gives', () => {
    expect(quietNote(keep('TCS'))).toBe('Kept as the 29th most held. It is sold if it falls below the 35th.')
    expect(whyLines(keep('TCS'), OCTOBER, 25)).toContain('It is the 29th most held stock. Stocks from the 26th to the 35th are kept, but not added to.')
    expect(quietNote(hold('Infosys'))).toBe('Close to its target share.')
  })
})

describe('the plan’s money', () => {
  it('says whether the plan needs new money or leaves some over', () => {
    expect(cashLine(plan())).toEqual({ label: 'Left over in Groww', value: 'about ₹54,422' })
    expect(cashLine(plan({ cash_needed: '13518.2000' }))).toEqual({ label: 'New money needed in Groww', value: 'about ₹13,518' })
  })

  it('words the tax of a plan whose every sale is estimated', () => {
    expect(taxLines(plan(), TWO_SALES)).toEqual([
      'Set aside for tax: about ₹6,150.',
      'Groww pays you the full sale money. The tax is yours to pay later.',
      'It uses ₹25,000 of your ₹1.25 lakh yearly long-term exemption.',
    ])
    expect(taxLines(plan({ tax: '-420.0000' }), TWO_SALES)[0]).toBe('These sales lower your tax for the year by about ₹420.')
    expect(taxLines(plan(), [])).toEqual(['This plan sells nothing, so it adds no tax.'])
  })

  it('says a figure that leaves sales out covers only the rest, whatever its sign', () => {
    expect(taxLines(plan({ tax_unestimated: 1, exemption_used: '25000.0000' }), [...TWO_SALES, sell('ITC', { step: step() }), NO_TRADES])).toEqual([
      'Tax on the 3 sales that could be estimated: about ₹6,150.',
      '1 sale is not in this figure.',
      'Upload your trades on Portfolio, Holdings to work it out there.',
      'Groww pays you the full sale money. The tax is yours to pay later.',
      'The sales that could be estimated use ₹25,000 of your ₹1.25 lakh yearly long-term exemption.',
    ])
    expect(taxLines(plan({ tax: '0.0000', tax_unestimated: 2, exemption_used: null }), [TWO_SALES[0]!, NO_TRADES, NO_STT]).slice(0, 2)).toEqual([
      'Tax on the sale that could be estimated: about ₹0.',
      '2 sales are not in this figure.',
    ])
    expect(taxLines(plan({ tax: '-4160.0000', tax_unestimated: 1 }), [...TWO_SALES, sell('ITC', { step: step() }), NO_TRADES]).slice(0, 2)).toEqual([
      'The 3 sales that could be estimated lower your tax for the year by about ₹4,160.',
      '1 sale is not in this figure.',
    ])
  })

  it('offers the trades upload only for a sale whose trades are missing, and gives a lot’s own reason', () => {
    expect(taxLines(plan({ tax_unestimated: 1, exemption_used: null }), [...TWO_SALES, NO_STT]).slice(0, 3)).toEqual([
      'Tax on the 2 sales that could be estimated: about ₹6,150.',
      '1 sale is not in this figure.',
      'Tata Steel: The lot bought on 2 Jan 2018 has no STT paid on its purchase.',
    ])
  })

  it('keeps each sale’s own reason after the reason that blocks the total', () => {
    expect(taxLines(plan({ tax: null, exemption_used: null, tax_unestimated: 1, tax_refused: 'No tax profile is set for 2026-27.' }), [...TWO_SALES, NO_STT])).toEqual([
      'Tax not estimated. No tax profile is set for 2026-27.',
      'Tata Steel: The lot bought on 2 Jan 2018 has no STT paid on its purchase.',
    ])
  })

  it('says why there is no tax figure, leading with the reason', () => {
    expect(
      taxLines(plan({ tax: null, exemption_used: null, tax_unestimated: 2, tax_refused: 'The plan’s 2 sales have no tax estimate, so there is no total.' }), [NO_TRADES, NO_STT]),
    ).toEqual([
      'Tax not estimated.',
      'The plan’s 2 sales have no tax estimate, so there is no total.',
      'Upload your trades on Portfolio, Holdings to work it out there.',
      'Tata Steel: The lot bought on 2 Jan 2018 has no STT paid on its purchase.',
    ])
    expect(taxLines(plan({ tax: null, exemption_used: null, tax_refused: 'No single verified rule gives the rate for the profile’s short-term gains.' }), TWO_SALES)).toEqual([
      'Tax not estimated. No single verified rule gives the rate for the profile’s short-term gains.',
    ])
  })

  it('shows a sale’s gain by term, or why it has none', () => {
    expect(gainLine(step())).toEqual({ kind: 'parts', parts: [{ label: 'Short-term gain', value: '3100.0000' }] })
    expect(gainLine(step({ short_gain: '-500.0000', long_gain: '1200.0000' }))).toEqual({
      kind: 'parts',
      parts: [
        { label: 'Short-term loss', value: '-500.0000' },
        { label: 'Long-term gain', value: '1200.0000' },
      ],
    })
    expect(gainLine(step({ short_gain: null, tax_refused: 'No trades in Cipla are on file.' }))).toEqual({ kind: 'text', text: 'Not in the tax estimate' })
    expect(gainLine(step({ short_gain: '0.0000', long_gain: '0.0000' }))).toEqual({ kind: 'text', text: 'No gain or loss' })
    const even = step({ short_gain: '0.0000', long_gain: '0.0000', tax_refused: 'The lot bought on 2 Jan 2018 has no STT paid on its purchase.' })
    expect(rowTaxNote(even, gainLine(even))).toBe('Not in the tax estimate')
    const none = step({ short_gain: null, tax_refused: 'No trades in Cipla are on file.' })
    expect(rowTaxNote(none, gainLine(none))).toBeNull()
  })

  it('says when waiting turns shares long-term, and the saving at the plan’s prices', () => {
    expect(longTermLine(step({ long_term_on: '2027-01-12', long_term_shares: '40', wait_saves: '930.0000' }))).toBe(
      '40 shares turn long-term on 12 Jan 2027. Sold after that, their gain is taxed at 12.5% instead of 20%. At the plan’s prices, waiting until then would save about ₹930 of tax.',
    )
    expect(longTermLine(step())).toBeNull()
  })

  it.each(['0.0000', '0.4000', '-4160.0000'])('gives no saving sentence for a saving of %s', (saves) => {
    expect(longTermLine(step({ long_term_on: '2027-01-12', long_term_shares: '40', wait_saves: saves }))).toBe(
      '40 shares turn long-term on 12 Jan 2027. Sold after that, their gain is taxed at 12.5% instead of 20%.',
    )
  })

  it('follows the cash through the buys', () => {
    expect(cashAfterLine(buyStep())).toEqual({ text: 'Cash left after this: about ₹1,20,500', short: false })
    expect(cashAfterLine(buyStep({ cash_after: '-13518.0000' }))).toEqual({ text: 'New money needed by here: about ₹13,518', short: true })
  })

  it('notes what Groww shows of a step', () => {
    expect(growwNote(step({ groww_done: true, groww_quantity: '0' }))).toBe('Groww shows this step done.')
    expect(growwNote(step({ groww_differs: true, groww_quantity: '120', expected_quantity: '36' }))).toBe('Groww shows 120 shares. After this step you should hold 36 shares.')
    expect(growwNote(step({ split_since: '2026-12-02', groww_differs: true, groww_quantity: '36', placed_at: '2026-11-25T10:00:00+05:30' }))).toBe(
      'A split or bonus on 2 Dec 2026 changed the share count. This step’s count is from before it.',
    )
    expect(growwNote(step())).toBeNull()
  })
})

describe('the cards and the header', () => {
  it('says when tracking began, and nothing of a return yet', () => {
    expect(trackingSentence('2026-11-26')).toBe('Tracking began on 26 Nov 2026. Once 30 days have passed, this card compares your Groww stocks with the Nifty 50.')
    expect(trackingSentence(null)).toBe('Tracking begins with your first plan.')
  })

  it('counts the sales and the purchases a buy below one share leaves out', () => {
    const actions = [sell('Cipla'), trim('Reliance Industries'), buy('ICICI Bank'), buy('MRF', { sizing: { kind: 'below_one_share' } }), hold('Infosys')]
    expect(matchSentence('41.20', actions, true, true)).toBe('of your stock money is already where the fund list puts it. This plan calls for 2 sales and 1 purchase.')
    expect(matchSentence('41.20', [hold('Infosys')], false, true)).toBe(
      'of your stock money is already where the fund list puts it. Following the list today would take no sales and no purchases.',
    )
    expect(matchSentence(null, actions, true, true)).toMatch(/cannot be worked out/)
    expect(matchSentence(null, [buy('ICICI Bank')], false, false)).toBe('Your Groww holdings have to sync first. Then this card shows how close you are to the fund list.')
  })

  it('dates the fund holdings to the month’s last day', () => {
    expect(holdingsAgeLine('2026-10', '2026-11-25T09:00:00+05:30')).toBe('Fund holdings as of 31 Oct 2026, 25 days old')
  })
})

describe('the price notes and the sector', () => {
  it('shows the fund month’s range as context, never as a limit', () => {
    expect(pricesNote(buy('ICICI Bank'), OCTOBER)).toBe(
      'The October low and high are where it traded while the funds bought it, shown for context and not as a limit. The market price may change before you place it in Groww.',
    )
    expect(pricesNote(buy('Eternal', { price: price('331.00', null) }), OCTOBER)).toBe('The market price may change before you place it in Groww.')
  })

  it('reads the sector’s trend plainly, with no score', () => {
    expect(sectorSentence({ code: 'FIN', name: 'Financial Services', stage: 'underway', composite: '0.84', run_at: '2026-11-21T18:00:00+05:30' })).toBe(
      'Financial Services has been beating the Nifty 500 for more than 8 weeks.',
    )
    expect(sectorSentence({ code: 'IT', name: 'Information Technology', stage: null, composite: null, run_at: '2026-11-21T18:00:00+05:30' })).toBe(
      'Information Technology has no trend reading yet.',
    )
  })
})

describe('the summary lines', () => {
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

  it('says why there is no plan yet, naming the stocks a split is being applied to', () => {
    expect(waitingNote('incomplete_groww_sync')).toBe(
      'Groww holds a stock the app does not know yet, so no plan is built. See Settings, System. Do not act on the share counts below until this clears.',
    )
    expect(waitingNote('split_pending', ['Tata Steel', 'Eternal'])).toBe(
      'A split or bonus is being applied to Tata Steel and Eternal, so the plan waits until the prices and Groww’s share count both show it. Do not act on the share counts below until this clears.',
    )
  })

  it('with a plan, warns only when Groww’s latest sync is old, not the plan', () => {
    expect(stalePlanNote('2026-11-30T09:00:00+05:30', '2026-11-30T08:10:00+05:30')).toBeNull()
    expect(stalePlanNote('2026-11-30T09:00:00+05:30', '2026-11-25T16:30:00+05:30')).toBe(
      'Groww last synced on 25 Nov 2026. What it shows of each step may be out of date.',
    )
  })

  it('says what a preview’s sells free and its buys cost', () => {
    expect(cashSentence([sell('Hindustan Unilever'), buy('ICICI Bank')])).toBe(
      'Selling and trimming frees about ₹43,400. Buying and adding costs about ₹54,700, so the full list needs about ₹11,300 of new money.',
    )
    expect(cashSentence([keep('TCS')])).toBeNull()
  })

  it('dates the prices by the newest close behind any action', () => {
    expect(pricesLine([buy('ICICI Bank'), sell('Cipla')], false)).toBe('Prices are closing prices from 21 Nov 2026.')
    expect(pricesLine([buy('No Price Co', { price: null })], false)).toBeNull()
  })

  it('dates a plan’s prices by the closes it was built on, not the latest', () => {
    expect(pricesLine([buy('ICICI Bank', { step: buyStep() }), sell('Cipla', { step: step() })], true)).toBe('The plan’s prices are closing prices from 24 Nov 2026.')
    expect(pricesLine([buy('ICICI Bank', { step: buyStep({ plan_price_day: '2026-11-20' }) }), sell('Cipla', { step: step() })], true)).toBe(
      'The plan’s prices are the latest closes on file when it was built, up to 24 Nov 2026.',
    )
  })
})

describe('the cash he states', () => {
  it('reads the amount he types, commas and all, and never as a number', () => {
    expect(readCash('54,000')).toEqual({ cash: '54000' })
    expect(readCash('1,23,456.50')).toEqual({ cash: '123456.50' })
    expect(readCash(' 0 ')).toEqual({ cash: '0' })
    expect(readCash('007')).toEqual({ cash: '7' })
    expect(readCash('5,40,000')).toEqual({ cash: '540000' })
    expect(readCash('1,00,00,000')).toEqual({ cash: '10000000' })
    expect(readCash('540,000')).toEqual({ cash: '540000' })
    expect(readCash('1,234,567.5')).toEqual({ cash: '1234567.5' })
    expect(readCash('999999999999.99')).toEqual({ cash: '999999999999.99' })
  })

  it('refuses a comma that is not in a grouping, so a slip cannot change the amount', () => {
    const shape = { problem: 'Use digits, commas and one decimal point with at most two places, such as 54,000.' }
    for (const typed of ['54,0000', '54,50', '54,00', ',54,,000,', '5,4,000', '540,00,0', '54,000,']) expect(readCash(typed)).toEqual(shape)
  })

  it('refuses an empty field, letters, signs and more than two decimal places', () => {
    expect(readCash('')).toEqual({ problem: 'Enter the money waiting in Groww. Enter 0 if none of it is for stocks.' })
    const shape = { problem: 'Use digits, commas and one decimal point with at most two places, such as 54,000.' }
    for (const typed of ['54k', '₹54000', '-5', '1e3', '54000.', '.5', '1.234', '1.2.3', '5 000']) expect(readCash(typed)).toEqual(shape)
    expect(readCash('1000000000000')).toEqual({ problem: 'That is more than the app can hold. Check the amount.' })
    expect(readCash('123456789012345')).toEqual({ problem: 'That is more than the app can hold. Check the amount.' })
  })

  it('asks again when the amount is more than his stocks are worth', () => {
    expect(extraZeroCheck('5400000', '600000.0000')).toBe('₹54,00,000 is more than your stocks are worth (about ₹6,00,000). Check for an extra zero.')
    expect(extraZeroCheck('54000', '600000.0000')).toBeNull()
    expect(extraZeroCheck('600000', '600000.0000')).toBeNull()
  })

  it('shows the paise he typed in the second confirm, and asks nothing when he holds no stocks', () => {
    expect(extraZeroCheck('54000.49', '54000.0000')).toBe('₹54,000.49 is more than your stocks are worth (about ₹54,000). Check for an extra zero.')
    expect(extraZeroCheck('100000', '0.0000')).toBeNull()
  })

  it('words each refusal of a rebuild', () => {
    const refused = (overrides: Partial<PlanRebuildRefused>): PlanRebuildRefused => ({
      detail: 'Refused.',
      reason: 'plan_changed',
      waiting_for: [],
      name: null,
      placed_at: null,
      synced_at: null,
      ...overrides,
    })
    expect(rebuildRefusedNote(refused({ reason: 'tick_after_sync', name: 'Cipla', placed_at: '2026-11-25T11:02:00+05:30', synced_at: '2026-11-25T08:50:00+05:30' }))).toBe(
      'You ticked Cipla on 25 Nov 2026, 11:02 IST. Groww’s shares are from 25 Nov 2026, 08:50 IST. Rebuild after Groww’s next sync.',
    )
    expect(rebuildRefusedNote(refused({ reason: 'plan_changed' }))).toBe(
      'The plan changed since this page loaded. The page now shows the current plan. Close this and open it again to rebuild it.',
    )
    expect(rebuildRefusedNote(refused({ reason: 'no_fund_list' }))).toBe('No fund list is loaded yet, so there is nothing to build a plan from.')
    expect(rebuildRefusedNote(refused({ reason: 'split_pending', waiting_for: ['Tata Steel'] }))).toBe(
      'A split or bonus is being applied to Tata Steel, so the plan waits until the prices and Groww’s share count both show it. Do not act on the share counts below until this clears.',
    )
    expect(rebuildRefusedNote(refused({ reason: 'stale_groww_sync' }))).toBe('A plan is made once Groww syncs again. Its last sync is older than the last trading day.')
  })

  it('says what money a plan was built with', () => {
    expect(builtWithLine(plan({ cash_stated: true, cash: '54000.0000' }))).toBe('Built with ₹54,000 of money in Groww')
    expect(builtWithLine(plan({ cash_stated: true, cash: '0.0000' }))).toBe('Built with no money in Groww')
    expect(builtWithLine(plan())).toBeNull()
  })

  it('lists the money already in Groww between the buys’ charges and the total, only when he stated it', () => {
    expect(costLines(plan({ cash_stated: true, cash: '54000.0000' })).map((line) => line.label)).toEqual([
      'Sales',
      'Charges on the sales',
      'Buys',
      'Charges on the buys',
      'Money already in Groww',
    ])
    expect(costLines(plan()).map((line) => line.label)).not.toContain('Money already in Groww')
  })

  it('explains money left over, and a top-up the charges cause, when the plan counts cash', () => {
    const stated = { cash_stated: true, cash: '54000.0000' }
    expect(cashNote(plan({ ...stated, cash_needed: '-1200.0000' }))).toBe('Money can stay unspent when your stocks are already within 1 point of their targets.')
    expect(cashNote(plan({ ...stated, cash_needed: '90.0000' }))).toBe('Charges come on top of the buys, so a small top-up can be needed.')
    // More than the charges: they do not explain it.
    expect(cashNote(plan({ ...stated, cash_needed: '5000.0000' }))).toBeNull()
    expect(cashNote(plan({ cash_needed: '-1200.0000' }))).toBeNull()
    expect(cashNote(plan({ ...stated, cash_needed: '0.0000' }))).toBeNull()
  })

  it('warns of a split recorded after the plan was built', () => {
    expect(lateSplitNote(plan({ late_split: ['Tata Steel'] }))).toBe(
      'A split or bonus on Tata Steel was recorded after this plan was built. The plan is wrong for Tata Steel and its other amounts may be off. Rebuild it before you place any step.',
    )
    expect(lateSplitNote(plan())).toBeNull()
  })

  it('says a share is of his stocks and Groww money when the plan counts cash, and a sale’s of his stocks', () => {
    expect(whyLines(trim('Reliance Industries', { step: step() }), OCTOBER, 25, true)).toContain(
      'Its target is 6.2% of your stocks and Groww money. You held 25.74% of your stocks and Groww money when the plan was built.',
    )
    expect(rowReason(trim('Reliance Industries', { step: step() }), OCTOBER, 25, true)).toBe(
      'It is the 4th most held stock, but it took more of your stocks and Groww money than its target share when the plan was built.',
    )
    expect(whyLines(sell('Old Co', { standing: null, step: step() }), OCTOBER, 25, true)).toContain('Its target is 0%. You held 6.2% of your stocks when the plan was built.')
    expect(shareBarTitle(hold('Infosys', { step: step() }), true)).toBe('Your share of your stocks and Groww money when the plan was built')
    expect(shareBarTitle(sell('Cipla', { step: step() }), true)).toBe('Your share of your stocks when the plan was built')
    expect(matchSentence('41.20', [], true, true, true)).toBe('of your stocks and Groww money is already where the fund list puts it. This plan calls for no sales and no purchases.')
  })
})
