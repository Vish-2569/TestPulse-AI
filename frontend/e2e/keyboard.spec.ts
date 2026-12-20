import { expect, test } from '@playwright/test'
import { TestPulse } from './support/testpulse'

test('Tab reaches the nav tabs and Enter navigates', async ({ page }) => {
  const app = new TestPulse(page)
  await app.open()
  await expect(page.getByRole('region', { name: 'Run success rate', exact: true })).toBeVisible()
  const nav = page.getByRole('navigation', { name: 'Repository sections' })
  const overviewTab = nav.getByRole('link', { name: 'Overview' })
  const failuresTab = nav.getByRole('link', { name: 'Failures' })
  await expect(overviewTab).toHaveAttribute('aria-current', 'page')

  // Tab from the top of the page until focus lands on the first nav tab.
  for (let presses = 0; presses < 15; presses += 1) {
    if (await overviewTab.evaluate((element) => element === document.activeElement)) break
    await page.keyboard.press('Tab')
  }
  await expect(overviewTab).toBeFocused()

  await page.keyboard.press('Tab')
  await expect(failuresTab).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/\/failures$/)
  await expect(failuresTab).toHaveAttribute('aria-current', 'page')
  await expect(overviewTab).not.toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('heading', { level: 1, name: 'Failure groups' })).toBeVisible()
})
