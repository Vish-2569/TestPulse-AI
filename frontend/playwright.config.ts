import { spawnSync } from 'node:child_process'
import { defineConfig, devices } from '@playwright/test'
import { API_PORT, API_URL, BACKEND_DIR, backendPython, WEB_PORT, WEB_URL } from './e2e/support/env'

const CI = Boolean(process.env.CI)

/**
 * Fail at once when another E2E run holds the run lock. Playwright starts the web servers before
 * globalSetup (which takes and holds the lock), so without this check a second run would first
 * trip over the busy ports. Only the runner process of `playwright test` checks, not workers.
 */
function refuseConcurrentRuns(): void {
  if (process.env.TEST_WORKER_INDEX !== undefined || !process.argv.includes('test')) return
  const check = spawnSync(backendPython(), ['-m', 'scripts.e2e_lock', '--check'], {
    cwd: BACKEND_DIR,
    encoding: 'utf8',
  })
  if (check.status === 3) throw new Error('Another E2E run is in progress')
  // 4: PostgreSQL is unreachable; the script printed one line saying where and what to do.
  // Printed as is: a thrown error would add Playwright's stack trace below it.
  if (check.status === 4) {
    console.error(check.stderr.trim())
    process.exit(1)
  }
  if (check.status !== 0) {
    throw new Error(`Could not check the E2E run lock: ${check.stderr || check.error?.message || check.status}`)
  }
}

refuseConcurrentRuns()

/**
 * End-to-end tests against the real API and a real, separate database (testpulse_e2e).
 * The API runs with AI disabled and the startup schema check off; globalSetup re-seeds the
 * database before every run. See docs/e2e-testing.md.
 */
export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  fullyParallel: false,
  workers: 1,
  retries: CI ? 2 : 0,
  forbidOnly: CI,
  // Keep Vitest's test-results/junit.xml: Playwright empties its output folder on every run.
  outputDir: 'test-results/e2e-artifacts',
  reporter: [
    ['list'],
    ['html', { outputFolder: 'playwright-report', open: 'never' }],
    ['junit', { outputFile: 'test-results/e2e-junit.xml' }],
  ],
  use: {
    baseURL: WEB_URL,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `"${backendPython()}" -m scripts.e2e_server --port ${API_PORT}`,
      cwd: BACKEND_DIR,
      url: `${API_URL}/api/health`,
      // Never reuse a server: one started elsewhere could point at another database.
      reuseExistingServer: false,
      timeout: 60_000,
      stdout: 'pipe',
    },
    {
      // --bypass-lock: a developer's own `npm run dev` may already be running for this project.
      command: `npx vite --host 127.0.0.1 --port ${WEB_PORT} --strictPort --bypass-lock`,
      url: WEB_URL,
      env: { API_PROXY_TARGET: API_URL },
      reuseExistingServer: false,
      timeout: 60_000,
      stdout: 'pipe',
    },
  ],
})
