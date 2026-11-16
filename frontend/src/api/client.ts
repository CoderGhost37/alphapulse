import createClient from 'openapi-fetch'
import type { paths } from './schema'

// Same-origin: the Vite dev server proxies the api's paths (see vite.config.ts) and a
// production proxy does the same, so the browser never needs CORS. The origin is absolute
// because Request rejects relative URLs outside a page, and `fetch` is looked up per call so
// a test can replace it.
export const api = createClient<paths>({
  baseUrl: globalThis.location.origin,
  fetch: (request) => globalThis.fetch(request),
})
