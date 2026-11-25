import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { withPlaced, type PickAction, type PicksToday } from '../api/picks'
import { add, buy, buyStep, hold, keep, plan, planned, PORTFOLIO, price, sell, standing, step, today, trim } from '../test/picks'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

type Answer = PicksToday | Response

interface Tick {
  path: string
  body: unknown
}

/**
 * Answers each read of Today in turn, the last one again after that, or with `reads()` each
 * time, and each tick with `placed(tick)`. Returns the ticks sent.
 */
function stubToday(reads: Answer[] | (() => Answer), placed: (tick: Tick) => Answer | Promise<Answer> = () => json({ detail: 'not stubbed' }, 500)) {
  const ticks: Tick[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname
      if (path === '/api/picks/today') {
        const answer = typeof reads === 'function' ? reads() : reads.length > 1 ? reads.shift() : reads[0]
        return answer instanceof Response ? answer : json(answer)
      }
      if (request.method === 'PUT' && path.startsWith('/api/picks/plan/')) {
        const tick = { path, body: await request.json() }
        ticks.push(tick)
        const answer = await placed(tick)
        return answer instanceof Response ? answer : json(answer)
      }
      return json({})
    }),
  )
  return ticks
}

const TICKED_AT = '2026-11-25T10:00:00+05:30'

function isinOf(tick: Tick): string {
  return tick.path.split('/')[6] ?? ''
}

/**
 * A server that saves each tick as it arrives and answers reads with what is saved. `delay`
 * holds back a tick's answer, which states what was saved when the tick arrived. `reads` counts
 * the reads of Today.
 */
function stubServer(start: PicksToday, delay: (tick: Tick) => Promise<void> = async () => {}, reads = { count: 0 }) {
  let saved = start
  return stubToday(
    () => {
      reads.count += 1
      return saved
    },
    async (tick) => {
      const placed = (tick.body as { placed: boolean }).placed
      saved = withPlaced(saved, saved.plan?.id ?? 0, isinOf(tick), placed ? TICKED_AT : null)
      const answer = saved
      await delay(tick)
      return answer
    },
  )
}

const ICICI = buy('ICICI Bank', {
  sector: { code: 'FIN', name: 'Financial Services', stage: 'underway', composite: '0.84', run_at: '2026-11-21T18:00:00+05:30' },
  news: [{ heading: 'Bank lending grows as household borrowing rises', link: 'https://example.test/lending', published_at: '2026-11-19T10:00:00+05:30', source: 'upstox' }],
})
const ALL = [sell('Hindustan Unilever'), trim('Reliance Industries'), ICICI, add('HDFC Bank'), hold('Infosys'), keep('TCS')]

async function stepOf(name: string) {
  return within(await screen.findByRole('region', { name: new RegExp(name) }))
}

function row(scope: ReturnType<typeof within>, name: string) {
  return scope.getByRole('button', { name: new RegExp(name) })
}

function dialog() {
  return within(screen.getByRole('dialog', { name: 'Recommendation details' }))
}

describe('Today with a plan', () => {
  it('heads the page with the month, the plan and its progress, and not his stock value', async () => {
    stubToday([planned(ALL, { plan: plan({ steps_done: 1 }) })])
    renderApp('/')
    expect(
      await screen.findByText('October 2026 list from 472 of 480 fund schemes. The plan’s prices are closing prices from 24 Nov 2026.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Plan from the October 2026 fund list' })).toBeInTheDocument()
    expect(screen.getByText('Fund holdings as of 31 Oct 2026, 24 days old')).toBeInTheDocument()
    expect(screen.getByText('This plan stands until the next list, due about 10 Dec 2026')).toBeInTheDocument()
    expect(screen.getByText('Groww synced 25 Nov 2026')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: '1 of 4 steps done' })).toHaveAttribute('value', '1')
    expect(screen.queryByText(/7,00,000/)).not.toBeInTheDocument()
    expect(screen.queryByText(/preview/i)).not.toBeInTheDocument()
  })

  it('shows the two cards on top, with no return figure', async () => {
    stubToday([planned(ALL)])
    renderApp('/')
    const since = within(await screen.findByRole('region', { name: 'Since you started' }))
    expect(since.getByText('Tracking began on 25 Nov 2026. Once 30 days have passed, this card compares your Groww stocks with the Nifty 50.')).toBeInTheDocument()
    expect(since.queryByText(/%/)).not.toBeInTheDocument()
    const close = screen.getByRole('region', { name: 'How close you are' })
    expect(close).toHaveTextContent('41% of your stock money is already where the fund list puts it. This plan calls for 2 sales and 2 purchases.')
    expect(close).toHaveTextContent('Stocks you keep just outside the list are left out of this figure.')
  })

  it('lists the sales as step 1 and the buys as step 2, in that order', async () => {
    stubToday([planned([buy('ICICI Bank'), sell('Cipla')])])
    renderApp('/')
    await stepOf('Sell and trim')
    const headings = screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)
    expect(headings.indexOf('Step 1. Sell and trim')).toBeLessThan(headings.indexOf('Step 2. Buy and add'))
    expect(screen.getByText('Do these first to free cash.')).toBeInTheDocument()
    expect(screen.getByText('Buy once the sale money shows in Groww. It can take until the next trading day. Check Available to invest in Groww first.')).toBeInTheDocument()
  })

  it('shows a sale’s size, reason, gain and charges, and no tax on the row', async () => {
    stubToday([planned(ALL)])
    renderApp('/')
    const sale = row(await stepOf('Sell and trim'), 'Hindustan Unilever')
    expect(sale).toHaveTextContent('Hindustan UnileverSell')
    expect(sale).toHaveTextContent('Sell all 18 shares about ₹43,400')
    expect(sale).toHaveTextContent('It is now the 140th most held stock. A stock is kept down to the 35th.')
    expect(sale).toHaveTextContent('Short-term gain Up ▲+₹3,100.00')
    expect(sale).toHaveTextContent('Charges about ₹24')
    expect(sale).not.toHaveTextContent(/tax/i)
    expect(row(await stepOf('Sell and trim'), 'Reliance Industries')).toHaveTextContent('Sell 84 shares about ₹1,08,000')
  })

  it('says on the row when a sale is not in the tax estimate', async () => {
    stubToday([
      planned([
        sell('Cipla', { step: step({ short_gain: null, tax_refused: 'No trades in Cipla are on file.' }) }),
        trim('Reliance Industries', { step: step({ tax_refused: 'The lot bought on 2 Jan 2018 has no STT paid on its purchase.' }) }),
      ]),
    ])
    renderApp('/')
    const sales = await stepOf('Sell and trim')
    expect(row(sales, 'Cipla')).toHaveTextContent('Not in the tax estimate')
    expect(row(sales, 'Reliance Industries')).toHaveTextContent('Short-term gain Up ▲+₹3,100.00Not in the tax estimate')
  })

  it('says a sale with no gain or loss is not in the tax estimate', async () => {
    stubToday([planned([sell('Cipla', { step: step({ short_gain: '0.0000', long_gain: '0.0000', tax_refused: 'The lot bought on 2 Jan 2018 has no STT paid on its purchase.' }) })])])
    renderApp('/')
    expect(row(await stepOf('Sell and trim'), 'Cipla')).toHaveTextContent('No gain or lossNot in the tax estimate')
  })

  it('leads a done step with Done and what the plan said', async () => {
    stubToday([planned([buy('ICICI Bank', { step: buyStep({ groww_done: true, groww_quantity: '39.000000' }) }), sell('Cipla', { step: step({ placed_at: TICKED_AT }) })])])
    renderApp('/')
    expect(row(await stepOf('Buy and add'), 'ICICI Bank')).toHaveTextContent('Done The plan was to buy 39 shares.')
    expect(row(await stepOf('Sell and trim'), 'Cipla')).toHaveTextContent('Done The plan was to sell all 18 shares.')
  })

  it('leads a buy Groww shows part done with the shares left to buy', async () => {
    const user = userEvent.setup()
    const partly = buy('ICICI Bank', {
      sizing: { kind: 'shares', shares: 100, amount: '140200.0000' },
      step: buyStep({ expected_quantity: '100.000000', groww_quantity: '60.000000', groww_differs: true, shares_left: '40.000000' }),
    })
    stubToday([planned([partly])])
    renderApp('/')
    const shown = row(await stepOf('Buy and add'), 'ICICI Bank')
    expect(shown).toHaveTextContent('40 more shares to buy Groww shows 60 of the 100 shares the plan aims for.')
    expect(shown).not.toHaveTextContent('Buy 100 shares')
    expect(shown).not.toHaveTextContent('You hold none')
    await user.click(shown)
    expect(dialog().getByText('40 more shares to buy. Groww shows 60 of the 100 shares the plan aims for.')).toBeInTheDocument()
  })

  it('shows a buy’s size, charges and the cash left after it', async () => {
    stubToday([planned([ICICI, add('HDFC Bank', { step: buyStep({ cash_after: '-13518.0000' }) })])])
    renderApp('/')
    const buys = await stepOf('Buy and add')
    expect(row(buys, 'ICICI Bank')).toHaveTextContent('Buy 39 shares about ₹54,700')
    expect(row(buys, 'ICICI Bank')).toHaveTextContent('Cash left after this: about ₹1,20,500')
    expect(row(buys, 'ICICI Bank')).toHaveTextContent('Charges about ₹15')
    expect(row(buys, 'HDFC Bank')).toHaveTextContent('Buy 43 more shares about ₹42,400')
    expect(row(buys, 'HDFC Bank')).toHaveTextContent('New money needed by here: about ₹13,518')
  })

  it('shows a buy that cannot be sized as a row with no tick', async () => {
    stubToday([planned([buy('MRF', { sizing: { kind: 'below_one_share' } }), buy('ICICI Bank')])])
    renderApp('/')
    const buys = await stepOf('Buy and add')
    expect(row(buys, 'MRF')).toHaveTextContent('Cannot buy One share costs more than this stock’s share of your money.')
    expect(buys.queryByRole('checkbox', { name: /MRF/ })).not.toBeInTheDocument()
    expect(buys.getByRole('checkbox', { name: 'Placed ICICI Bank in Groww' })).toBeInTheDocument()
  })

  it('notes when Groww shows a step done, a different count, or a split', async () => {
    stubToday([
      planned([
        sell('Cipla', { step: step({ groww_done: true, groww_quantity: '0' }) }),
        sell('Hindustan Unilever', { step: step({ groww_differs: true, groww_quantity: '20' }) }),
        trim('Reliance Industries', { step: step({ split_since: '2026-12-02', groww_differs: true, groww_quantity: '280', expected_quantity: '56' }) }),
      ]),
    ])
    const user = userEvent.setup()
    renderApp('/')
    const sales = await stepOf('Sell and trim')
    expect(row(sales, 'Cipla')).toHaveTextContent('Groww shows this step done.')
    expect(row(sales, 'Hindustan Unilever')).toHaveTextContent('Groww shows 20 shares. After this step you should hold 0 shares.')
    await user.click(row(sales, 'Hindustan Unilever'))
    expect(dialog().getByRole('region', { name: 'What Groww shows' })).toHaveTextContent('Groww shows 20 shares. After this step you should hold 0 shares.')
  })

  it('leads a step with a split since its price with the warning, in the row and the dialog', async () => {
    const user = userEvent.setup()
    stubToday([planned([trim('Reliance Industries', { step: step({ split_since: '2026-12-02', groww_differs: true, groww_quantity: '280', expected_quantity: '56' }) })])])
    renderApp('/')
    const shown = row(await stepOf('Sell and trim'), 'Reliance Industries')
    expect(shown).toHaveTextContent(
      'A split or bonus on 2 Dec 2026 changed the share count. Check this step before you place it. The plan said to sell 84 shares, counted before the change.',
    )
    expect(shown).not.toHaveTextContent('Sell 84 shares about')
    await user.click(shown)
    expect(
      dialog().getByText(
        'A split or bonus on 2 Dec 2026 changed the share count. Check this step before you place it. The plan said to sell 84 shares, counted before the change.',
      ),
    ).toBeInTheDocument()
  })

  it('says what Groww shows of a ticked buy that Groww holds fewer of', async () => {
    const user = userEvent.setup()
    const ticked = buy('ICICI Bank', {
      sizing: { kind: 'shares', shares: 100, amount: '140200.0000' },
      step: buyStep({ placed_at: TICKED_AT, expected_quantity: '100.000000', groww_quantity: '60.000000', groww_differs: true, shares_left: '40.000000' }),
    })
    stubToday([planned([ticked])])
    renderApp('/')
    const shown = row(await stepOf('Buy and add'), 'ICICI Bank')
    expect(shown).toHaveTextContent('Done The plan was to buy 100 shares.')
    expect(shown).toHaveTextContent('You ticked this step. Groww shows 60 shares, and the plan aims for 100.')
    await user.click(shown)
    expect(dialog().getByRole('region', { name: 'What Groww shows' })).toHaveTextContent('You ticked this step. Groww shows 60 shares, and the plan aims for 100.')
    expect(dialog().queryByText(/If you skip this step/)).not.toBeInTheDocument()
  })

  it('warns about an old Groww sync, not an old plan', async () => {
    const fresh = { plan: plan({ built_at: '2026-11-20T09:40:00+05:30', holdings_as_of: '2026-11-19', groww_synced_at: '2026-11-25T08:10:00+05:30' }) }
    stubToday([planned(ALL, { ...fresh, portfolio: { ...PORTFOLIO, holdings_as_of: '2026-11-19' } })])
    renderApp('/')
    await stepOf('Sell and trim')
    expect(screen.queryByText(/out of date/)).not.toBeInTheDocument()
  })

  it('shows a banner when the list was corrected after the plan was built', async () => {
    stubToday([planned(ALL, { plan: plan({ list_changed_on: '2026-11-28' }) })])
    renderApp('/')
    expect(
      await screen.findByText('The October 2026 fund list was corrected on 28 Nov 2026, after this plan was built. The plan keeps its steps and your ticks.'),
    ).toBeInTheDocument()
  })
})

describe('the cost card', () => {
  async function costCard() {
    return screen.findByRole('region', { name: 'What the plan costs' })
  }

  it('lists the sales, the buys and their charges, then the cash, with the tax apart', async () => {
    stubToday([planned(ALL)])
    renderApp('/')
    const card = await costCard()
    expect(card).toHaveTextContent(
      'Salesabout ₹1,51,488Charges on the salesabout ₹84Buysabout ₹97,119Charges on the buysabout ₹31Left over in Growwabout ₹54,422',
    )
    const tax = within(card).getByRole('region', { name: 'Tax' })
    expect(tax).toHaveTextContent('Set aside for tax: about ₹6,150.')
    expect(tax).toHaveTextContent('Groww pays you the full sale money. The tax is yours to pay later.')
    expect(tax).toHaveTextContent('It uses ₹25,000 of your ₹1.25 lakh yearly long-term exemption.')
    expect(tax).toHaveTextContent('Based on trades uploaded up to 20 Nov 2026.')
    expect(card).toHaveTextContent('Charges are estimates. Check them against a Groww contract note.')
  })

  it.each([
    ['an estimate', plan(), ['Set aside for tax: about ₹6,150.']],
    [
      'a negative figure with a sale left out',
      plan({ tax: '-4160.0000', tax_unestimated: 1 }),
      ['The sale that could be estimated lowers your tax for the year by about ₹4,160.', '1 sale is not in this figure.'],
    ],
    [
      'no sale estimable',
      plan({ tax: null, exemption_used: null, tax_unestimated: 2, tax_refused: 'The plan’s 2 sales have no tax estimate, so there is no total.' }),
      ['Tax not estimated.', 'The plan’s 2 sales have no tax estimate, so there is no total.', 'Upload your trades on Portfolio, Tax to work it out there.'],
      [
        sell('Hindustan Unilever', { step: step({ short_gain: null, tax_refused: 'No trades in HINDUNILVR are on file.', tax_refused_kind: 'trades' }) }),
        trim('Reliance Industries', { step: step({ short_gain: null, tax_refused: 'No trades in RELIANCE are on file.', tax_refused_kind: 'trades' }) }),
      ],
    ],
    [
      'the profile’s reason',
      plan({ tax: null, exemption_used: null, tax_refused: 'No single verified rule gives the rate for the profile’s short-term gains.' }),
      ['Tax not estimated. No single verified rule gives the rate for the profile’s short-term gains.'],
    ],
  ])('words the tax with %s', async (_, shown, lines, sales: PickAction[] = []) => {
    stubToday([planned([...sales, ...ALL.filter((action) => !sales.some((sale) => sale.isin === action.isin))], { plan: shown })])
    renderApp('/')
    const tax = within(await costCard()).getByRole('region', { name: 'Tax' })
    expect([...tax.children].slice(0, lines.length).map((line) => line.textContent)).toEqual(lines)
  })

  it('says how much new money the buys need, and shows the tax note', async () => {
    stubToday([planned(ALL, { plan: plan({ cash_needed: '13518.0000', tax_note: 'Your tax profile is for 2025-26, so its gains are left out.' }) })])
    renderApp('/')
    const card = await costCard()
    expect(card).toHaveTextContent('New money needed in Growwabout ₹13,518')
    expect(card).toHaveTextContent('Your tax profile is for 2025-26, so its gains are left out.')
  })
})

describe('the Placed tick', () => {
  it('ticks at once, sends the tick and shows the answer', async () => {
    const user = userEvent.setup()
    const ticks = stubServer(planned(ALL))
    renderApp('/')
    const box = await screen.findByRole('checkbox', { name: 'Placed Hindustan Unilever in Groww' })
    expect(box).not.toBeChecked()
    await user.click(box)
    expect(box).toBeChecked()
    await waitFor(() => expect(screen.getByRole('progressbar', { name: '1 of 4 steps done' })).toBeInTheDocument())
    expect(ticks).toEqual([{ path: `/api/picks/plan/7/lines/${ALL[0]?.isin}/placed`, body: { placed: true } }])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps two quick ticks when the first one’s answer comes last', async () => {
    const user = userEvent.setup()
    const start = planned(ALL)
    let answerFirst = () => {}
    const firstHeld = new Promise<void>((resolve) => (answerFirst = resolve))
    const reads = { count: 0 }
    const ticks = stubServer(start, (tick) => (isinOf(tick) === ALL[0]?.isin ? firstHeld : Promise.resolve()), reads)
    renderApp('/')
    const first = await screen.findByRole('checkbox', { name: 'Placed Hindustan Unilever in Groww' })
    const second = screen.getByRole('checkbox', { name: 'Placed ICICI Bank in Groww' })
    await user.click(first)
    await user.click(second)
    await waitFor(() => expect(ticks).toHaveLength(2))
    // The second tick has settled and read Today again; the first is still being saved.
    await waitFor(() => expect(reads.count).toBe(2))
    expect(first).toBeDisabled()
    await waitFor(() => expect(second).toBeEnabled())
    // The first answer holds only the first tick. Once it settles, Today is read again.
    answerFirst()
    await waitFor(() => expect(reads.count).toBe(3))
    await waitFor(() => expect(first).toBeEnabled())
    await waitFor(() => expect(screen.getByRole('progressbar', { name: '2 of 4 steps done' })).toBeInTheDocument())
    expect(screen.getByRole('checkbox', { name: 'Placed Hindustan Unilever in Groww' })).toBeChecked()
    expect(screen.getByRole('checkbox', { name: 'Placed ICICI Bank in Groww' })).toBeChecked()
    expect(screen.getByRole('progressbar', { name: '2 of 4 steps done' })).toBeInTheDocument()
  })

  it('shows the value being saved while a refetch from another tick says otherwise', async () => {
    const user = userEvent.setup()
    let saved = planned(ALL)
    let saveFirst = () => {}
    const firstArrived = new Promise<void>((resolve) => (saveFirst = resolve))
    stubToday(
      () => saved,
      async (tick) => {
        // The first tick is saved only once released; the second at once.
        if (isinOf(tick) === ALL[0]?.isin) await firstArrived
        saved = withPlaced(saved, saved.plan?.id ?? 0, isinOf(tick), TICKED_AT)
        return saved
      },
    )
    renderApp('/')
    const first = await screen.findByRole('checkbox', { name: 'Placed Hindustan Unilever in Groww' })
    const second = screen.getByRole('checkbox', { name: 'Placed ICICI Bank in Groww' })
    await user.click(first)
    await user.click(second)
    // The second tick settles and reads Today, which does not have the first tick yet.
    await waitFor(() => expect(second).toBeEnabled())
    await waitFor(() => expect(screen.getByRole('progressbar', { name: '1 of 4 steps done' })).toBeInTheDocument())
    expect(first).toBeChecked()
    saveFirst()
    await waitFor(() => expect(first).toBeEnabled())
    await waitFor(() => expect(screen.getByRole('progressbar', { name: '2 of 4 steps done' })).toBeInTheDocument())
    expect(first).toBeChecked()
    expect(second).toBeChecked()
  })

  it('works from the keyboard', async () => {
    const user = userEvent.setup()
    const ticks = stubServer(planned(ALL))
    renderApp('/')
    const box = await screen.findByRole('checkbox', { name: 'Placed ICICI Bank in Groww' })
    box.focus()
    await user.keyboard(' ')
    expect(box).toBeChecked()
    await waitFor(() => expect(ticks).toHaveLength(1))
  })

  it('takes the tick back and says why when it cannot be saved', async () => {
    const user = userEvent.setup()
    let refuse: (answer: Response) => void = () => {}
    stubToday([planned(ALL)], () => new Promise<Response>((resolve) => (refuse = resolve)))
    renderApp('/')
    const box = await screen.findByRole('checkbox', { name: 'Placed Reliance Industries in Groww' })
    await user.click(box)
    expect(box).toBeChecked()
    expect(screen.getByRole('progressbar', { name: '1 of 4 steps done' })).toBeInTheDocument()
    refuse(json({ detail: 'The database is busy.' }, 503))
    expect(await screen.findByRole('alert')).toHaveTextContent('The tick could not be saved (HTTP 503). The database is busy.')
    expect(box).not.toBeChecked()
    expect(screen.getByRole('progressbar', { name: '0 of 4 steps done' })).toBeInTheDocument()
  })

  it('clears a tick', async () => {
    const user = userEvent.setup()
    const ticks = stubServer(planned([sell('Cipla', { step: step({ placed_at: TICKED_AT }) })], { plan: plan({ steps_done: 1, steps_total: 1 }) }))
    renderApp('/')
    const box = await screen.findByRole('checkbox', { name: 'Placed Cipla in Groww' })
    expect(box).toBeChecked()
    await user.click(box)
    expect(box).not.toBeChecked()
    await waitFor(() => expect(ticks).toEqual([expect.objectContaining({ body: { placed: false } })]))
    expect(screen.getByRole('progressbar', { name: '0 of 1 step done' })).toBeInTheDocument()
  })

  it('reads the plan again and says so when the plan changed', async () => {
    const user = userEvent.setup()
    const next = planned([sell('Cipla')], { plan: plan({ id: 8, steps_total: 1 }) })
    stubToday([planned(ALL), next], () => json({ detail: 'Plan 7 is not the current plan.' }, 409))
    renderApp('/')
    await user.click(await screen.findByRole('checkbox', { name: 'Placed Hindustan Unilever in Groww' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The plan changed since this page loaded, so the tick was not saved. The page now shows the current plan.',
    )
    expect(await screen.findByRole('checkbox', { name: 'Placed Cipla in Groww' })).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: 'Placed Hindustan Unilever in Groww' })).not.toBeInTheDocument()
  })
})

describe('Today with no plan yet', () => {
  it('shows a preview with no ticks, and why there is no plan', async () => {
    stubToday([today(ALL, { plan_waiting: 'stale_groww_sync' })])
    renderApp('/')
    expect(await screen.findByRole('heading', { level: 2, name: 'Preview from the October 2026 fund list' })).toBeInTheDocument()
    expect(screen.getByText('This is a preview, not a plan, so it has no ticks. Its numbers move with each price and each Groww sync.')).toBeInTheDocument()
    expect(screen.getByText('A plan is made once Groww syncs again. Its last sync is older than the last trading day.')).toBeInTheDocument()
    expect(screen.getByText(/^Selling and trimming frees about ₹1,51,000\./)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'What the plan costs' })).not.toBeInTheDocument()
    expect(screen.getByText('Tracking begins with your first plan.')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'How close you are' })).toHaveTextContent('Following the list today would take 2 sales and 2 purchases.')
    expect(row(await stepOf('Sell and trim'), 'Hindustan Unilever')).toHaveTextContent('Sell all 18 shares about ₹43,400')
  })

  it.each([
    [{ kind: 'below_one_share' } as const, 'Cannot buy One share costs more than this stock’s share of your money.'],
    [{ kind: 'no_price' } as const, 'No share count No price is on file yet.'],
    [{ kind: 'no_budget' } as const, 'No share count None of your holdings has a price yet.'],
  ])('says why a buy has no share count: $kind', async (sizing, text) => {
    stubToday([today([buy('MRF', { sizing })])])
    renderApp('/')
    expect(row(await stepOf('Buy and add'), 'MRF')).toHaveTextContent(text)
  })

  it('says a split being applied holds the plan back, naming the stock', async () => {
    stubToday([today(ALL, { plan_waiting: 'split_pending', waiting_for: ['Tata Steel'] })])
    renderApp('/')
    expect(
      await screen.findByText(
        'A split or bonus is being applied to Tata Steel, so the plan waits until the prices and Groww’s share count both show it. Do not act on the share counts below until this clears.',
      ),
    ).toBeInTheDocument()
    expect(row(await stepOf('Sell and trim'), 'Hindustan Unilever')).toHaveTextContent('Sell all 18 shares')
  })

  it('says when Groww holds a stock the app does not know', async () => {
    stubToday([today(ALL, { plan_waiting: 'incomplete_groww_sync' })])
    renderApp('/')
    expect(
      await screen.findByText(
        'Groww holds a stock the app does not know yet, so no plan is built. See Settings, System. Do not act on the share counts below until this clears.',
      ),
    ).toBeInTheDocument()
  })

  it('says when Groww holdings are not synced yet', async () => {
    stubToday([today([buy('ICICI Bank', { sizing: { kind: 'no_budget' }, target_value: null })], { plan_waiting: 'no_groww_sync', portfolio: { ...PORTFOLIO, holdings_as_of: null, stock_value: '0.0000' } })])
    renderApp('/')
    expect(await screen.findByText('Your Groww holdings are not synced yet, so buys show no share counts.')).toBeInTheDocument()
    expect(screen.getByText('A plan is made once your Groww holdings have synced.')).toBeInTheDocument()
    expect(row(await stepOf('Buy and add'), 'ICICI Bank')).toHaveTextContent('No share count Groww holdings are not synced yet.')
  })

  it.each([
    ['a holding with no price', PORTFOLIO, 'A stock you hold has no price on file yet, so how close you are cannot be worked out.'],
    ['no Groww sync', { ...PORTFOLIO, holdings_as_of: null }, 'Your Groww holdings have to sync first. Then this card shows how close you are to the fund list.'],
  ])('words the match card with no figure, for %s', async (_, portfolio, words) => {
    stubToday([today(ALL, { portfolio, match: { pct: null } })])
    renderApp('/')
    const card = await screen.findByRole('region', { name: 'How close you are' })
    expect(card).toHaveTextContent(words)
    expect(card).not.toHaveTextContent('%')
  })

  it('warns when Groww’s holdings are days old', async () => {
    stubToday([today(ALL, { portfolio: { ...PORTFOLIO, holdings_as_of: '2026-11-18' } })])
    renderApp('/')
    expect(await screen.findByText('Groww last confirmed your holdings on 18 Nov 2026. The share counts below may be out of date.')).toBeInTheDocument()
  })
})

describe('Nothing to do, the notices and the footer', () => {
  it.each([
    ['Hold', 'Infosys', 'Close to its target share.', 'Its target is 3.7% of your stock money. You held 3.72% when the plan was built, close enough to leave as it is.'],
    ['Keep', 'TCS', 'Kept as the 29th most held. It is sold if it falls below the 35th.', 'It is the 29th most held stock.'],
  ])('lists a %s under Nothing to do and explains it', async (_, name, note, why) => {
    const user = userEvent.setup()
    stubToday([planned(ALL)])
    renderApp('/')
    const toggle = await screen.findByRole('button', { name: /Nothing to do · 2 holdings/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    await user.click(toggle)
    const button = screen.getByRole('button', { name: new RegExp(name) })
    expect(button).toHaveTextContent(note)
    await user.click(button)
    expect(dialog().getByRole('region', { name: 'Why' })).toHaveTextContent(why)
  })

  it('names unpriced holdings and the ETFs it leaves alone', async () => {
    stubToday([today([hold('Infosys')], { portfolio: { ...PORTFOLIO, unpriced: ['Tiny Co'], left_alone: ['Nippon India ETF Gold BeES', 'Nippon India Silver ETF'] } })])
    renderApp('/')
    expect(await screen.findByText('No price is on file yet for Tiny Co, so your stock value leaves them out.')).toBeInTheDocument()
    expect(screen.getByText('Gold and silver ETFs stay as they are: Nippon India ETF Gold BeES and Nippon India Silver ETF.')).toBeInTheDocument()
  })

  it('explains how the list is made and the words it uses', async () => {
    stubToday([planned(ALL)])
    renderApp('/')
    const method = await screen.findByRole('region', { name: 'How the list is made' })
    expect(method).toHaveTextContent('The list is the 25 Indian stocks that India’s diversified equity funds hold the most.')
    expect(method).toHaveTextContent('This plan is a suggestion. You can do all of it, part of it or none. The fund list is weeks old when it arrives, and prices move.')
    const words = within(screen.getByRole('region', { name: 'Words on this screen' }))
    expect(words.getAllByRole('term').map((term) => term.textContent)).toEqual(['Trim', 'Add', 'Keep', 'Hold', 'Scheme', 'Rank', 'Target share'])
  })

  it('says plainly when no fund list has been loaded', async () => {
    stubToday([today([], { status: 'no_fund_data', month: null, portfolio: null })])
    renderApp('/')
    expect(await screen.findByText('The first month of fund holdings has not been loaded yet. Suggestions appear here once it is.')).toBeInTheDocument()
  })

  it('keeps the page when the read fails and reads again on request', async () => {
    const user = userEvent.setup()
    stubToday([json({ detail: 'boom' }, 503), today(ALL)])
    renderApp('/')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Today’s suggestions could not be loaded (HTTP 503).')
    expect(screen.getByRole('heading', { level: 1, name: 'Today' })).toBeInTheDocument()
    await user.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('region', { name: /Sell and trim/ })).toBeInTheDocument()
  })
})

describe('Today details dialog', () => {
  it('opens from a row click outside the tick, and not from the tick', async () => {
    const user = userEvent.setup()
    stubServer(planned(ALL))
    renderApp('/')
    await user.click(await screen.findByRole('checkbox', { name: 'Placed ICICI Bank in Groww' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await user.click(screen.getByText('It is the 1st most held stock on the fund list. You held none when the plan was built.'))
    expect(dialog().getByRole('heading', { level: 3, name: 'ICICI Bank' })).toBeInTheDocument()
  })

  it('gives a buy that joined the list its step, the bar and its reasons', async () => {
    const user = userEvent.setup()
    // The only pick, so the list is one stock long and the 31st was off it.
    stubToday([planned([buy('Eternal', { standing: standing(1, 31), industry: 'Retailing', price: price('1520.00', '1460.00', '1390.00'), step: buyStep({ drift_pct: '8.42' }) })])])
    renderApp('/')
    await user.click(row(await stepOf('Buy and add'), 'Eternal'))
    const panel = dialog()
    expect(panel.getByText('Buy 39 shares at the market, about ₹1,402 each.')).toBeInTheDocument()
    expect(panel.getByText('The plan priced it at ₹1,402, the close on 24 Nov 2026.')).toBeInTheDocument()
    expect(panel.getByText('₹1,520 at the last close, 8.4% above the plan’s price.')).toBeInTheDocument()
    expect(panel.getByText('If you skip this step, you do not buy it.')).toBeInTheDocument()
    expect(panel.getByRole('region', { name: 'Your share and the target' })).toHaveTextContent('You held 0%Target 10%')
    const why = within(panel.getByRole('region', { name: 'Why' }))
    expect(why.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'It joined the fund list in October. 31st most held in September, 1st in October.',
      '234 of the 472 schemes read hold it.',
      '46 schemes bought more in October and 31 sold some.',
      'Its target is 10% of your stock money. You held none when the plan was built.',
      'The fund files list it under Retailing.',
    ])
    expect(panel.getByRole('region', { name: 'Money' })).toHaveTextContent('Cash left after this: about ₹1,20,500, at the plan’s prices.')
    expect(panel.queryByText(/Rank \d/)).not.toBeInTheDocument()
  })

  it('says a sell no scheme holds has nowhere to go, with its gain, charges and tax timing', async () => {
    const user = userEvent.setup()
    stubToday([
      planned([
        sell('Old Co', {
          standing: null,
          step: step({ short_gain: '3100.0000', long_gain: '850.0000', long_term_on: '2027-01-12', long_term_shares: '6', wait_saves: '620.0000' }),
        }),
      ]),
    ])
    renderApp('/')
    await user.click(row(await stepOf('Sell and trim'), 'Old Co'))
    const panel = dialog()
    expect(panel.getByText('Sell all 18 shares at the market, about ₹2,410 each.')).toBeInTheDocument()
    expect(panel.getByRole('region', { name: 'Why' })).toHaveTextContent(
      'No scheme we read holds it. None of the 472 schemes read for October 2026 has it.Its target is 0% of your stock money. You held 6.2% of your stock money when the plan was built.',
    )
    const money = panel.getByRole('region', { name: 'Gain and tax' })
    expect(money).toHaveTextContent('Short-term gain Up ▲+₹3,100.00')
    expect(money).toHaveTextContent('Long-term gain Up ▲+₹850.00')
    expect(money).toHaveTextContent('Charges about ₹24, an estimate.')
    expect(money).toHaveTextContent(
      '6 shares turn long-term on 12 Jan 2027. Sold after that, their gain is taxed at 12.5% instead of 20%. At the plan’s prices, waiting until then would save about ₹620 of tax.',
    )
    expect(panel.getByText('If you skip this step, you keep your 18 shares.')).toBeInTheDocument()
  })

  it('shows the sector trend with no score, recent news and the prices behind a step', async () => {
    const user = userEvent.setup()
    stubToday([today(ALL)])
    renderApp('/')
    await user.click(row(await stepOf('Buy and add'), 'ICICI Bank'))
    const panel = dialog()
    expect(panel.getByRole('region', { name: 'Sector' })).toHaveTextContent('Financial Services has been beating the Nifty 500 for more than 8 weeks.')
    expect(panel.getByRole('region', { name: 'Sector' })).not.toHaveTextContent('0.84')
    expect(panel.getByRole('link', { name: 'Bank lending grows as household borrowing rises' })).toHaveAttribute('href', 'https://example.test/lending')
    expect(panel.getByText('19 Nov')).toBeInTheDocument()
    const prices = panel.getByRole('region', { name: 'Prices behind this suggestion' })
    expect(prices).toHaveTextContent('Last close₹1,402.00October low₹1,318.00October high₹1,438.60')
    expect(panel.getByRole('region', { name: 'Money' })).toHaveTextContent('Charges, gains and tax are worked out once a plan is made.')
  })

  it('opens from a row by keyboard, keeps focus inside and returns it to the row on Escape', async () => {
    const user = userEvent.setup()
    stubToday([today([sell('Hindustan Unilever', { news: ICICI.news }), buy('ICICI Bank')])])
    renderApp('/')
    const button = row(await stepOf('Sell and trim'), 'Hindustan Unilever')
    button.focus()
    await user.keyboard('{Enter}')
    const panel = dialog()
    expect(panel.getByRole('region', { name: 'Why' })).toHaveTextContent('A stock is kept down to the 35th.')
    const close = panel.getByRole('button', { name: 'Close' })
    const news = panel.getByRole('link', { name: 'Bank lending grows as household borrowing rises' })
    expect(close).toHaveFocus()
    await user.tab({ shift: true })
    expect(news).toHaveFocus()
    await user.tab()
    expect(close).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(button).toHaveFocus())
  })

  it('closes from its Close button and returns focus to the row', async () => {
    const user = userEvent.setup()
    stubToday([planned(ALL)])
    renderApp('/')
    const button = row(await stepOf('Sell and trim'), 'Reliance Industries')
    await user.click(button)
    await user.click(dialog().getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(button).toHaveFocus())
  })

  it('closes when the backdrop is clicked', async () => {
    const user = userEvent.setup()
    stubToday([planned(ALL)])
    renderApp('/')
    await user.click(row(await stepOf('Buy and add'), 'ICICI Bank'))
    dialog()
    const backdrop = document.querySelector('[data-slot="modal-overlay"]')
    if (!(backdrop instanceof HTMLElement)) throw new Error('Modal backdrop is missing')
    await user.click(backdrop)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})
