import { expect, test, type Page } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test.use({ viewport: { width: 375, height: 800 } })

async function expectNoHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow, 'page is wider than the viewport').toBeLessThanOrEqual(0)
}

const PAGES: Record<string, (app: TestPulse, page: Page) => Promise<void>> = {
  overview: async (app, page) => {
    await app.overview()
    await expect(page.getByRole('region', { name: 'Latest runs' })).toBeVisible()
  },
  failures: async (app, page) => {
    await app.failures()
    await expect(page.getByRole('list', { name: 'Failure groups' })).toBeVisible()
  },
  'failure detail': async (app, page) => {
    await app.openGroup(SEED.groups.xss)
    await expect(page.getByRole('region', { name: 'Evidence' })).toBeVisible()
  },
  'flaky test': async (app, page) => {
    await app.openFlakyTest(SEED.flakyTest)
    await expect(page.getByRole('region', { name: 'Run history on main' }).getByRole('group')).toHaveCount(2)
  },
  run: async (app, page) => {
    await app.openRun(SEED.runs.newFailure)
    await expect(page.getByRole('list', { name: 'Failures' })).toBeVisible()
  },
}

for (const [name, open] of Object.entries(PAGES)) {
  test(`${name} page fits 375 px and the nav works`, async ({ page }) => {
    const app = new TestPulse(page)
    await open(app, page)
    await expectNoHorizontalScroll(page)
    const nav = page.getByRole('navigation', { name: 'Repository sections' })
    for (const tab of ['Overview', 'Failures', 'Flaky tests', 'Runs']) {
      await expect(nav.getByRole('link', { name: tab })).toBeVisible()
    }
    await nav.getByRole('link', { name: 'Runs' }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Runs' })).toBeVisible()
    await expectNoHorizontalScroll(page)
  })
}
