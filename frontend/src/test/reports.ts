import type { Consensus, Report } from '../api/reports'

function cite(page: number, quote: string) {
  return {
    parse_id: 31,
    page_number: page,
    quote,
    policy: 'quote-check/1',
    start: 0,
    end: quote.length,
  }
}

const DOCUMENT = {
  id: 12,
  publisher: 'Example Securities',
  title: 'Bharat Gears initiation',
  published_on: '2026-11-18',
}

export function report(overrides: Partial<Report>): Report {
  return {
    id: 1,
    document: DOCUMENT,
    broker: 'Example Securities',
    report_date: '2026-11-18',
    rating: 'buy',
    rating_text: 'BUY',
    rating_citation: cite(1, 'Rating: BUY'),
    target_price: '1450.00000000',
    horizon_months: 12,
    target_citation: cite(1, 'Target price: Rs 1,450 (12 months)'),
    upside: '20.83',
    stale: false,
    estimates: [
      {
        fiscal_year: 2027,
        metric: 'revenue',
        value: '12450.5',
        unit: 'crore',
        citation: cite(2, 'Revenue'),
      },
      {
        fiscal_year: 2027,
        metric: 'eps',
        value: '45.2',
        unit: 'rupees',
        citation: cite(2, 'EPS'),
      },
      {
        fiscal_year: 2028,
        metric: 'revenue',
        value: '14320',
        unit: 'crore',
        citation: cite(2, 'Revenue'),
      },
      {
        fiscal_year: 2028,
        metric: 'eps',
        value: '53.85',
        unit: 'rupees',
        citation: cite(2, 'EPS'),
      },
    ],
    entered_at: '2026-11-20T16:20:00+05:30',
    changed_at: '2026-11-20T16:20:00+05:30',
    ...overrides,
  }
}

/** Two reports at a close of ₹1,200: a current Buy at ₹1,450 and a stale Hold at ₹1,100. */
export function consensusOf(isin: string): Consensus {
  return {
    isin,
    today: '2026-11-20',
    current_from: '2026-05-20',
    close: { day: '2026-11-18', price: '1200.00000000' },
    reports: [
      report({}),
      report({
        id: 2,
        document: { ...DOCUMENT, id: 13, title: 'Older note' },
        broker: 'Other Broking',
        report_date: '2026-03-20',
        rating: 'hold',
        rating_text: 'Neutral',
        target_price: '1100.00000000',
        upside: '-8.33',
        stale: true,
        estimates: [],
      }),
    ],
    summary: {
      current: 1,
      ratings: [
        { rating: 'buy', count: 1 },
        { rating: 'add', count: 0 },
        { rating: 'hold', count: 0 },
        { rating: 'reduce', count: 0 },
        { rating: 'sell', count: 0 },
        { rating: 'not_rated', count: 0 },
      ],
      with_target: 1,
      median_target: '1450.00000000',
      upside: '20.83',
    },
  }
}

export function noReports(isin: string): Consensus {
  const found = consensusOf(isin)
  return {
    ...found,
    reports: [],
    summary: {
      current: 0,
      ratings: found.summary.ratings.map((row) => ({ ...row, count: 0 })),
      with_target: 0,
      median_target: null,
      upside: null,
    },
  }
}
