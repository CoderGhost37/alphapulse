import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { PicksToday } from '../api/picks'
import { add, buy, hold, keep, PORTFOLIO, price, sell, standing, today, trim } from '../test/picks'
import { renderApp } from '../test/renderApp'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function stubToday(...answers: (PicksToday | Response)[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (request: Request) => {
      if (new URL(request.url).pathname === '/api/picks/today') {
        const answer = answers.length > 1 ? answers.shift() : answers[0]
        return answer instanceof Response ? answer : json(answer)
      }
      return json({})
    }),
  )
}

const ICICI = buy('ICICI Bank', {
  sector: { code: 'FIN', name: 'Financial Services', stage: 'underway', composite: '0.84', run_at: '2026-11-21T18:00:00+05:30' },
  news: [{ heading: 'Bank lending grows as household borrowing rises', link: 'https://example.test/lending', published_at: '2026-11-19T10:00:00+05:30', source: 'upstox' }],
})
const ALL = [sell('Hindustan Unilever'), trim('Reliance Industries'), ICICI, add('HDFC Bank'), hold('Infosys'), keep('TCS')]

async function group(name: string) {
  return within(await screen.findByRole('region', { name }))
}

function row(scope: ReturnType<typeof within>, name: string) {
  return scope.getByRole('button', { name: new RegExp(name) })
}

describe('Today', () => {
  it('heads the page with the month, his stock value and the counts', async () => {
    stubToday(today(ALL))
    renderApp('/')
    expect(
      await screen.findByText('October 2026 list from 472 of 480 fund schemes. Prices are closing prices from 21 Nov 2026.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Your stock value in Groww').nextElementSibling).toHaveTextContent('₹7,00,000')
    expect(screen.getByText('1 to sell, 1 to trim, 1 to buy, 1 to add').parentElement).toHaveTextContent(
      '1 to sell, 1 to trim, 1 to buy, 1 to add, 1 needs no change. Keep 1 more just outside the list.',
    )
  })

  it('lists Sell, Trim, Buy and Add in order and leaves out an empty group', async () => {
    stubToday(today([buy('ICICI Bank'), sell('Cipla')]))
    renderApp('/')
    await screen.findByRole('region', { name: 'Sell' })
    expect(screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)).toEqual(['Sell', 'Buy'])
  })

  it.each([
    ['Sell', 'Hindustan Unilever', 'All 18 shares about ₹43,400', 'Sell at the market, about ₹2,410.', 'A stock is kept down to rank 35, so your target is 0%. You hold 6.2%.'],
    ['Trim', 'Reliance Industries', '84 shares about ₹1,08,000', 'Trim at the market, about ₹1,287.', 'Target 6.2% of your stocks. You hold 25.74%.'],
    ['Buy', 'ICICI Bank', '39 shares about ₹54,700', 'Buy at up to ₹1,438. Last close ₹1,402.', 'Target 10% of your stocks. You hold 0%.'],
    ['Add', 'HDFC Bank', '43 shares about ₹42,400', 'Add at up to ₹1,012. Last close ₹987.', 'Target 10% of your stocks. You hold 3.67%.'],
  ])('shows a %s row and its Why in the detail panel', async (kind, name, size, priceText, why) => {
    const user = userEvent.setup()
    stubToday(today(ALL))
    renderApp('/')
    const button = row(await group(kind), name)
    expect(button).toHaveTextContent(`${kind}${name}`)
    expect(button).toHaveTextContent(size)
    expect(button).toHaveTextContent(priceText)
    await user.click(button)
    const panel = within(screen.getByRole('complementary', { name: 'Recommendation details' }))
    expect(panel.getByRole('heading', { level: 3, name })).toBeInTheDocument()
    expect(panel.getByRole('region', { name: 'Why' })).toHaveTextContent(why)
    expect(button).toHaveAttribute('aria-expanded', 'true')
  })

  it.each([
    ['Hold', 'Infosys', 'On target', 'You hold 3.72%, close enough to leave as it is.'],
    ['Keep', 'TCS', 'Rank 29', 'It ranks between 26 and 35, so you keep it and do not add to it.'],
  ])('lists a %s under No change needed and explains it', async (_, name, note, why) => {
    const user = userEvent.setup()
    stubToday(today(ALL))
    renderApp('/')
    const toggle = await screen.findByRole('button', { name: /No change needed · 2 holdings/ })
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const button = screen.getByRole('button', { name: new RegExp(name) })
    expect(button).toHaveTextContent(note)
    await user.click(button)
    expect(within(screen.getByRole('complementary', { name: 'Recommendation details' })).getByRole('region', { name: 'Why' })).toHaveTextContent(why)
  })

  it('shows the sector, recent news and the prices behind a suggestion', async () => {
    const user = userEvent.setup()
    stubToday(today(ALL))
    renderApp('/')
    await user.click(row(await group('Buy'), 'ICICI Bank'))
    const panel = within(screen.getByRole('complementary', { name: 'Recommendation details' }))
    expect(panel.getByRole('region', { name: 'Sector' })).toHaveTextContent(
      'Financial Services has been beating the Nifty 500 for more than 8 weeks. Its score against other sectors is +0.84, where 0 is average.',
    )
    expect(panel.getByRole('link', { name: 'Bank lending grows as household borrowing rises' })).toHaveAttribute('href', 'https://example.test/lending')
    expect(panel.getByText('19 Nov')).toBeInTheDocument()
    const prices = panel.getByRole('region', { name: 'Prices behind this suggestion' })
    expect(prices).toHaveTextContent('Last close₹1,402.00October low₹1,318.00October high₹1,438.60')
    expect(prices).toHaveTextContent('We use October’s highest trade as your limit because the funds that bought more did so during that month.')
  })

  it('says to wait when the price is above the month range, and says when no range is on file', async () => {
    const user = userEvent.setup()
    stubToday(today([buy('Eternal', { price: price('331.00', '318.90') }), buy('Coforge', { price: price('1695.00', null) })]))
    renderApp('/')
    const buys = await group('Buy')
    expect(row(buys, 'Eternal')).toHaveTextContent('Last close ₹331. Wait for ₹318 or lower.')
    expect(row(buys, 'Coforge')).toHaveTextContent('Last close ₹1,695.')
    await user.click(row(buys, 'Coforge'))
    expect(screen.getByText('No October prices are on file for this stock, so there is no price limit yet.')).toBeInTheDocument()
  })

  it.each([
    [{ kind: 'below_one_share' } as const, 'Less than one share', 'your target is below one share’s price'],
    [{ kind: 'no_price' } as const, 'No share count', 'no price on file yet'],
    [{ kind: 'no_budget' } as const, 'No share count', 'none of your holdings has a price yet'],
  ])('says why a buy has no share count: $kind', async (sizing, lead, note) => {
    stubToday(today([buy('MRF', { sizing })]))
    renderApp('/')
    expect(row(await group('Buy'), 'MRF')).toHaveTextContent(`${lead} ${note}`)
  })

  it('says when Groww holdings are not synced yet', async () => {
    stubToday(today([buy('ICICI Bank', { sizing: { kind: 'no_budget' }, target_value: null })], { portfolio: { ...PORTFOLIO, holdings_as_of: null, stock_value: '0.0000' } }))
    renderApp('/')
    expect(await screen.findByText('Your Groww holdings are not synced yet, so buys show no share counts.')).toBeInTheDocument()
    expect(screen.queryByText('Your stock value in Groww')).not.toBeInTheDocument()
    expect(row(await group('Buy'), 'ICICI Bank')).toHaveTextContent('No share count Groww holdings are not synced yet')
  })

  it('shows five rows of a long group and the rest on request', async () => {
    const user = userEvent.setup()
    const names = ['Eternal', 'Coforge', 'NTPC', 'ITC', 'TVS Motor', 'Federal Bank', 'Tech Mahindra']
    stubToday(today(names.map((name, index) => buy(name, { isin: `INEBUY${index}`, standing: standing(index + 1, null) }))))
    renderApp('/')
    const buys = await group('Buy')
    expect(buys.queryByRole('button', { name: /Federal Bank/ })).not.toBeInTheDocument()
    const more = buys.getByRole('button', { name: 'Show 2 more to buy' })
    await user.click(more)
    expect(buys.getByRole('button', { name: /Federal Bank/ })).toBeInTheDocument()
    expect(buys.getByRole('button', { name: /Tech Mahindra/ })).toBeInTheDocument()
    expect(more).toHaveAccessibleName('Show fewer')
  })

  it('names unpriced holdings and the ETFs it leaves alone', async () => {
    stubToday(today([hold('Infosys')], { portfolio: { ...PORTFOLIO, unpriced: ['Tiny Co'], left_alone: ['Nippon India ETF Gold BeES', 'Nippon India Silver ETF'] } }))
    renderApp('/')
    expect(await screen.findByText('No price is on file yet for Tiny Co, so your stock value leaves them out.')).toBeInTheDocument()
    expect(screen.getByText('Gold and silver ETFs stay as they are: Nippon India ETF Gold BeES and Nippon India Silver ETF.')).toBeInTheDocument()
    expect(screen.getByText('Nothing to buy or sell this month. 1 needs no change.')).toBeInTheDocument()
  })

  it('says plainly when no fund list has been loaded', async () => {
    stubToday(today([], { status: 'no_fund_data', month: null, portfolio: null }))
    renderApp('/')
    expect(await screen.findByText('The first month of fund holdings has not been loaded yet. Suggestions appear here once it is.')).toBeInTheDocument()
  })

  it('keeps the page when the read fails and reads again on request', async () => {
    const user = userEvent.setup()
    stubToday(json({ detail: 'boom' }, 503), today(ALL))
    renderApp('/')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Today’s suggestions could not be loaded (HTTP 503).')
    expect(screen.getByRole('heading', { level: 1, name: 'Today' })).toBeInTheDocument()
    await user.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('region', { name: 'Sell' })).toBeInTheDocument()
  })
})

describe('Today by keyboard', () => {
  it('opens the panel from a row and returns focus to it on Escape', async () => {
    const user = userEvent.setup()
    stubToday(today(ALL))
    renderApp('/')
    const button = row(await group('Buy'), 'ICICI Bank')
    button.focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('complementary', { name: 'Recommendation details' })).toBeInTheDocument()
    expect(button).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('complementary', { name: 'Recommendation details' })).not.toBeInTheDocument()
    expect(button).toHaveFocus()
    expect(button).toHaveAttribute('aria-expanded', 'false')
  })

  it('closes the panel from its Close button and returns focus to the row', async () => {
    const user = userEvent.setup()
    stubToday(today(ALL))
    renderApp('/')
    const button = row(await group('Trim'), 'Reliance Industries')
    await user.click(button)
    await user.click(within(screen.getByRole('complementary', { name: 'Recommendation details' })).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('complementary', { name: 'Recommendation details' })).not.toBeInTheDocument()
    expect(button).toHaveFocus()
  })

  it('opens a sheet on a phone that keeps focus inside and returns it on close', async () => {
    const user = userEvent.setup()
    vi.stubGlobal('innerWidth', 390)
    stubToday(today([sell('Hindustan Unilever', { news: ICICI.news }), buy('ICICI Bank')]))
    renderApp('/')
    const button = row(await group('Sell'), 'Hindustan Unilever')
    button.focus()
    await user.keyboard('{Enter}')
    const dialog = within(screen.getByRole('dialog', { name: 'Recommendation details' }))
    expect(dialog.getByRole('region', { name: 'Why' })).toHaveTextContent('so your target is 0%.')
    const close = dialog.getByRole('button', { name: 'Close' })
    const news = dialog.getByRole('link', { name: 'Bank lending grows as household borrowing rises' })
    expect(close).toHaveFocus()
    await user.tab({ shift: true })
    expect(news).toHaveFocus()
    await user.tab()
    expect(close).toHaveFocus()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    await waitFor(() => expect(button).toHaveFocus())
  })
})
