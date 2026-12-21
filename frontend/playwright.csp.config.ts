import { defineConfig, devices } from '@playwright/test'

/**
 * CSP check against the Docker stack (nginx serving the production build), separate from the
 * E2E suite, which runs the Vite dev server. Start the stack first (docs/docker.md), then:
 *   npm run csp:check                      (CSP_BASE_URL defaults to http://127.0.0.1:8090)
 */
export default defineConfig({
  testDir: './csp',
  workers: 1,
  retries: 0,
  forbidOnly: Boolean(process.env.CI),
  outputDir: 'test-results/csp-artifacts',
  reporter: [['list']],
  use: {
    baseURL: process.env.CSP_BASE_URL ?? 'http://127.0.0.1:8090',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
})
