import { existsSync, readFileSync } from 'node:fs'
import { defineConfig } from '@playwright/test'

/**
 * Tests the running stack through its proxy, so that the real security headers, cookies
 * and streaming take part. Uses the installed Google Chrome instead of downloading one.
 */
const settings = new URL('../.env', import.meta.url)
const port = existsSync(settings) && /^WEB_PORT=(\d+)/m.exec(readFileSync(settings, 'utf8'))?.[1]

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'node_modules/.tmp/e2e',
  fullyParallel: true,
  workers: 3,
  forbidOnly: Boolean(process.env['CI']),
  // No retries: a test that passes only sometimes has found something.
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: 'list',
  use: {
    baseURL: `http://localhost:${port || 8080}`,
    channel: 'chrome',
    locale: 'en-GB',
    trace: 'retain-on-failure',
  },
})
