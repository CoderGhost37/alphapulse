// Regenerates the typed API client from the backend's OpenAPI schema. Run with `bun run gen:api`.
//
// By default the schema is dumped from the FastAPI app in ../backend, which needs no database:
// the app builds its engine lazily and never connects while the schema is built. Set
// OPENAPI_URL to read it from a running api instead, for example http://127.0.0.1:8000/openapi.json.
import { execFileSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const schemaFile = resolve(frontend, 'src/api/openapi.json')
const typesFile = resolve(frontend, 'src/api/schema.d.ts')

const DUMP_SCHEMA = `
import json
from alphapulse.api import create_app
from alphapulse.settings import Settings

print(json.dumps(create_app(Settings()).openapi(), indent=2, sort_keys=True))
`

async function readSchema(): Promise<string> {
  const url = process.env.OPENAPI_URL
  if (url) {
    const response = await fetch(url)
    if (!response.ok) throw new Error(`${url} answered ${response.status}`)
    return JSON.stringify(await response.json(), null, 2)
  }
  return execFileSync('uv', ['run', 'python', '-c', DUMP_SCHEMA], {
    cwd: resolve(frontend, '../backend'),
    env: { ...process.env, DATABASE_URL: process.env.DATABASE_URL ?? 'postgresql://unused/unused' },
    encoding: 'utf8',
    // The schema passed the default 1 MiB in December 2026.
    maxBuffer: 64 * 1024 * 1024,
    stdio: ['ignore', 'pipe', 'inherit'],
  }).trim()
}

mkdirSync(dirname(schemaFile), { recursive: true })
writeFileSync(schemaFile, `${await readSchema()}\n`)
execFileSync(
  'node',
  [
    '--import',
    resolve(frontend, 'scripts/typescript6/register.mjs'),
    resolve(frontend, 'node_modules/openapi-typescript/bin/cli.js'),
    schemaFile,
    '-o',
    typesFile,
  ],
  { stdio: 'inherit' },
)
console.log(`wrote ${schemaFile} and ${typesFile}`)
