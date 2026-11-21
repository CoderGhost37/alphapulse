import type { Valuation, ValuationFigure, ValuationUpload, ValuationWindow } from '../api/valuation'

const STEPS = [
  'Open niftyindices.com in a browser and go to Reports, then Historical Data.',
  'Choose P/E, P/B & Div. Yield values and the index NIFTY 50.',
  'Pick a date range of at most one year, the most the page allows, and search.',
  'Download the table as CSV.',
  'Repeat for each year you want, then upload the files here. Overlapping years are fine.',
]

function reading(key: string, years: number | null, overrides: Partial<ValuationWindow>): ValuationWindow {
  return {
    key,
    years,
    start: '2016-11-20',
    days: 2470,
    first: '2016-11-21',
    last: '2026-11-20',
    below: 1600,
    equal: 3,
    percentile: '64.84',
    median: '22.1',
    middle: ['22.09', '22.11'],
    low: '17.15',
    high: '40.38',
    missing: null,
    ...overrides,
  }
}

function missing(key: string, years: number, start: string, first: string): ValuationWindow {
  return {
    key,
    years,
    start,
    days: null,
    first: null,
    last: null,
    below: null,
    equal: null,
    percentile: null,
    median: null,
    middle: [],
    low: null,
    high: null,
    missing: `The stored history starts on ${first}, so it does not reach ${years} years back to ${start}.`,
  }
}

function figure(
  key: ValuationFigure['figure'],
  name: string,
  unit: string,
  value: string,
  windows: ValuationWindow[],
): ValuationFigure {
  return { figure: key, name, unit, day: '2026-11-20', value, windows, missing: null }
}

export const UPLOAD: ValuationUpload = {
  id: 4,
  index_code: 'NIFTY 50',
  uploaded_at: '2026-11-21T10:00:00+05:30',
  file: { id: 81, name: 'NIFTY 50_PE_2026.csv', sha256: 'a'.repeat(64), fetched_at: '2026-11-21T10:00:00+05:30' },
  first_day: '2025-11-21',
  last_day: '2026-11-20',
  added: 248,
  revised: 0,
  unchanged: 1,
  rejected: 1,
  rejected_lines: [{ line: 7, text: 'NIFTY 50,27-Nov-2025,-,3.61,1.28', reason: 'has no P/E' }],
}

export const VALUATION: Valuation = {
  index_code: 'NIFTY 50',
  as_of: '2026-11-21T10:00:00+05:30',
  source: 'nse_indices',
  day: '2026-11-20',
  stale: null,
  stored_days: 3712,
  first_day: '2011-11-21',
  figures: [
    figure('pe', 'P/E', 'times', '22.45', [
      reading('all', null, { start: '2011-11-21', days: 3712, first: '2011-11-21', below: 2300, equal: 2, percentile: '61.99', median: '21.4', middle: ['21.4'] }),
      reading('10y', 10, {}),
      reading('5y', 5, { start: '2021-11-20', days: 1237, first: '2021-11-22', below: 500, equal: 1, percentile: '40.46', median: '22.75', middle: ['22.74', '22.76'] }),
    ]),
    figure('pb', 'P/B', 'times', '3.61', [reading('all', null, { percentile: '55.2', median: '3.45' }), reading('10y', 10, {}), reading('5y', 5, {})]),
    figure('div_yield', 'Dividend yield', 'percent', '1.28', [
      reading('all', null, { percentile: '30.1', median: '1.35' }),
      reading('10y', 10, {}),
      reading('5y', 5, {}),
    ]),
  ],
  latest_file: UPLOAD.file,
  latest_upload: UPLOAD,
  how_to_download: STEPS,
}

export const SHORT_VALUATION: Valuation = {
  ...VALUATION,
  stored_days: 4,
  first_day: '2026-11-17',
  stale: 'The latest stored day is 13 Nov 2026, 8 days ago. Upload this year’s file again for the days since.',
  figures: VALUATION.figures.map((item) => ({
    ...item,
    windows: [item.windows[0]!, missing('10y', 10, '2016-11-20', '17 Nov 2026'), missing('5y', 5, '2021-11-20', '17 Nov 2026')],
  })),
}

export const EMPTY_VALUATION: Valuation = {
  ...VALUATION,
  day: null,
  stored_days: 0,
  first_day: null,
  figures: VALUATION.figures.map((item) => ({
    ...item,
    day: null,
    value: null,
    windows: [],
    missing: 'Upload the Nifty 50 P/E history from niftyindices.com.',
  })),
  latest_file: null,
  latest_upload: null,
}
