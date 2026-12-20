import { expect, test } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test.describe('flaky test page', () => {
  test.beforeEach(async ({ page }) => {
    await new TestPulse(page).openFlakyTest(SEED.flakyTest)
  })

  test('explains the verdict in sentences', async ({ page }) => {
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(SEED.flakyTest)
    const verdict = page.getByRole('region', { name: 'Why it\'s marked “Flaky”' })
    await expect(verdict.getByRole('listitem')).toHaveText([
      'Passed and failed on the same commit d55dd22 (1 passed, 1 failed)',
      'Passed and failed on the same commit 4401242 (3 passed, 1 failed)',
      'Passed and failed on the same commit fa99f3b (1 passed, 1 failed)',
      'Passed and failed on the same commit db89e82 (1 passed, 1 failed)',
      'Result flipped 4 times in 10 runs (flip rate 44%; threshold 10%)',
    ])
  })

  test('history has one row per variant and squares link to the GitHub runs', async ({ page }) => {
    const history = page.getByRole('region', { name: 'Run history on main' })
    await expect(history.getByRole('group')).toHaveCount(2)
    const py311 = history.getByRole('group', { name: 'Variant py3.11' })
    const py312 = history.getByRole('group', { name: 'Variant py3.12' })
    // Ten runs on main (run 5 twice: the re-run attempt) for each variant.
    await expect(py311.getByRole('link')).toHaveCount(10)
    await expect(py312.getByRole('link')).toHaveCount(10)

    const failed = py312.getByRole('link', { name: /^Run #8, commit db89e82, failed/ })
    await expect(failed).toHaveAttribute('href', SEED.githubRun(8))
    await expect(failed).toHaveAttribute('target', '_blank')
    await expect(failed).toHaveAttribute('rel', 'noopener noreferrer')
    await expect(failed).toHaveText('✗')
    const rerun = py312.getByRole('link', { name: /^Run #5, commit 4401242, passed/ })
    await expect(rerun).toHaveAttribute('href', SEED.githubRun(5, 2))
    await expect(rerun).toHaveText('✓')
  })

  test('"See failure group" opens the group', async ({ page }) => {
    await page.getByRole('link', { name: 'See failure group' }).click()
    await expect(page).toHaveURL(/\/failures\/\d+$/)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(SEED.groups.flaky)
  })
})
