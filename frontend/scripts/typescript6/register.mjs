// openapi-typescript builds its output with the TypeScript compiler's JS API, which the native
// TypeScript 7 package does not ship. This hook points its `import "typescript"` at the
// @typescript/typescript6 package instead. It affects only the generator process.
import { register } from 'node:module'

register('./resolve.mjs', import.meta.url)
