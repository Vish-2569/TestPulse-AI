import { expect, test, type Page } from '@playwright/test'

/**
 * The built dashboard, served by nginx with its Content-Security-Policy, must not trigger a single
 * CSP violation: scripts, stylesheets, inline style attributes, images and connections.
 * Runs against a running Docker stack (docs/docker.md): npm run csp:check
 *
 * Every page reachable from the first repository is visited; with seeded data that includes the
 * detail pages. With CSP_ADMIN_PASSWORD set it also signs in through the header dialog first, so
 * admin-only controls are rendered too.
 */

const EXPECTED_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; " +
  "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"

type Violation = { directive: string; blocked: string; source: string; page: string }

declare global {
  interface Window {
    cspViolations: Violation[]
  }
}

async function recordViolations(page: Page): Promise<string[]> {
  const consoleMessages: string[] = []
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) consoleMessages.push(message.text())
  })
  await page.addInitScript(() => {
    window.cspViolations = []
    document.addEventListener('securitypolicyviolation', (event) => {
      window.cspViolations.push({
        directive: event.effectiveDirective,
        blocked: event.blockedURI || 'inline',
        source: `${event.sourceFile}:${event.lineNumber}`,
        page: location.pathname,
      })
    })
  })
  return consoleMessages
}

/** Open a page, let its data load, and return the violations it caused. */
async function visit(page: Page, path: string): Promise<Violation[]> {
  const response = await page.goto(path)
  expect(response?.headers()['content-security-policy']).toBe(EXPECTED_CSP)
  await page.waitForLoadState('networkidle')
  // Any heading in <main>: a page title, or an empty state ("No repositories") on an empty database.
  await expect(page.getByRole('main').getByRole('heading').first()).toBeVisible()
  return page.evaluate(() => window.cspViolations)
}

async function firstLink(page: Page, pattern: RegExp): Promise<string | undefined> {
  const hrefs = await page.locator('a[href]').evaluateAll((links) => links.map((link) => link.getAttribute('href') ?? ''))
  return hrefs.find((href) => pattern.test(href.split('?')[0]))
}

test('every dashboard page renders without a CSP violation', async ({ page }) => {
  const consoleMessages = await recordViolations(page)
  const violations: Violation[] = []
  const visited: string[] = []

  await page.goto('/')
  await page.waitForLoadState('networkidle')
  const adminPassword = process.env.CSP_ADMIN_PASSWORD
  if (adminPassword) {
    await page.getByRole('button', { name: 'Admin sign in' }).click()
    const dialog = page.getByRole('dialog', { name: 'Admin sign in' })
    await dialog.getByLabel('Password').fill(adminPassword)
    await dialog.getByRole('button', { name: 'Sign in' }).click()
    await expect(page.getByText('Signed in as admin')).toBeVisible()
  }

  const repo = new URL(page.url()).pathname.match(/^\/repos\/\d+/)?.[0]
  const pages = ['/', '/this-page-does-not-exist']
  if (repo) pages.push(repo, `${repo}/failures`, `${repo}/flaky`, `${repo}/runs`)

  for (const path of pages) {
    violations.push(...(await visit(page, path)))
    visited.push(path)
    // Follow the first detail link of each list page (failure group, test, run).
    const detail = repo && (await firstLink(page, new RegExp(`^${repo}/(failures|tests|runs)/\\d+$`)))
    if (detail && !visited.includes(detail)) {
      violations.push(...(await visit(page, detail)))
      visited.push(detail)
    }
  }

  test.info().annotations.push({ type: 'visited', description: visited.join(', ') })
  console.log(`Visited ${visited.length} pages: ${visited.join(', ')}`)
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([])
  expect(consoleMessages).toEqual([])
})
