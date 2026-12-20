import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

const PAGES: Record<string, (app: TestPulse, page: Page) => Promise<void>> = {
  overview: async (app, page) => {
    await app.overview()
    await expect(page.getByRole('region', { name: 'Run success rate', exact: true })).toContainText('%')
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
  test(`${name} page has no serious or critical accessibility violations`, async ({ page }) => {
    await open(new TestPulse(page), page)
    const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
    const blocking = results.violations.filter((violation) => ['serious', 'critical'].includes(violation.impact ?? ''))
    for (const violation of blocking) {
      console.log(
        `[${violation.impact}] ${violation.id}: ${violation.help}\n` +
          violation.nodes.map((node) => `  ${node.target.join(' ')}: ${node.failureSummary ?? ''}`).join('\n'),
      )
    }
    expect(blocking.map((violation) => violation.id)).toEqual([])
  })
}
