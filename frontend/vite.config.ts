import os from 'node:os'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Paths the dev server forwards to the api process. The browser always talks to its own
// origin, so there is no CORS setup and nothing to configure for production behind a proxy.
const apiTarget = process.env.VITE_API_PROXY_TARGET ?? 'http://127.0.0.1:8000'
const apiPaths = ['/healthz', '/api', '/openapi.json']

export default defineConfig({
  plugins: [react()],
  server: {
    fs: { allow: ['.', '../docs/brand'] },
    proxy: Object.fromEntries(apiPaths.map((path) => [path, { target: apiTarget }])),
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
    // vitest's default is one worker less than the CPUs, which is one on the 2-CPU VPS.
    maxWorkers: Math.max(2, os.availableParallelism()),
    // A loaded host can take several times the default 5 s; a test that hangs still fails.
    testTimeout: 30_000,
  },
})
