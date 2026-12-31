import createClient from 'openapi-fetch'
import type { paths } from './schema'

/** Sent on every request. The api refuses a change without it, and another site cannot add it. */
export const CSRF_HEADER = 'X-AlphaPulse-CSRF'

let unauthorized: (() => void) | null = null
let portfolioLocked: (() => void) | null = null

/** The app shell sets this to send the browser to the login screen when a session ends. */
export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorized = handler
}

/** The app shell sets this to lock this browser's screens when the api says the portfolio is locked. */
export function setPortfolioLockedHandler(handler: (() => void) | null) {
  portfolioLocked = handler
}

/** What the api answers a portfolio route while the portfolio is locked to this browser. */
export const PORTFOLIO_LOCKED = 423

// Same-origin: the Vite dev server proxies the api's paths (see vite.config.ts) and a
// production proxy does the same, so the browser never needs CORS. The origin is absolute
// because Request rejects relative URLs outside a page, and `fetch` is looked up per call so
// a test can replace it.
export const api = createClient<paths>({
  baseUrl: globalThis.location.origin,
  fetch: async (request) => {
    request.headers.set(CSRF_HEADER, '1')
    const response = await globalThis.fetch(request)
    // The login route answers 401 for a wrong password; that is the login form's to show.
    if (response.status === 401 && new URL(request.url).pathname !== '/api/auth/login') {
      unauthorized?.()
    }
    // An unlock lasts 12 hours, so it can end while the app is open.
    if (response.status === PORTFOLIO_LOCKED) portfolioLocked?.()
    return response
  },
})
