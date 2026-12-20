import { expect, test } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test.describe('overview', () => {
  test('KPI tiles show the seeded values', async ({ page }) => {
    const app = new TestPulse(page)
    await app.open()
    const tile = (name: string) => page.getByRole('region', { name, exact: true })
    await expect(tile('Run success rate')).toContainText('50%')
    await expect(tile('Run success rate')).toContainText('5 of 10 runs')
    await expect(tile('Open failure groups')).toContainText('3')
    await expect(tile('Open failure groups')).toContainText('3 new')
    await expect(tile('Flaky tests')).toContainText('1')
    await expect(tile('Flaky tests')).toContainText('0 failing')
    await expect(tile('Median CI duration')).toContainText('1m 55s')
  })

  test('switching the window updates the URL and the tiles', async ({ page }) => {
    const app = new TestPulse(page)
    await app.open()
    const successRate = page.getByRole('region', { name: 'Run success rate', exact: true })
    await expect(successRate).toContainText('5 of 10 runs')

    await page.getByText('7 days', { exact: true }).click()
    await expect(page).toHaveURL(/\?days=7$/)
    await expect(page.getByRole('radio', { name: '7 days' })).toBeChecked()
    // Runs 1-3 are more than six days old.
    await expect(successRate).toContainText('3 of 7 runs')

    await page.getByText('30 days', { exact: true }).click()
    await expect(page).toHaveURL(/\?days=30$/)
    await expect(successRate).toContainText('5 of 10 runs')
  })

  test('the top failure group link opens its detail page', async ({ page }) => {
    const app = new TestPulse(page)
    await app.open()
    const top = page.getByRole('region', { name: 'Top failure groups' }).getByRole('link').first()
    await expect(top).toHaveText(SEED.groups.flaky)
    await top.click()
    await expect(page).toHaveURL(/\/failures\/\d+$/)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(SEED.groups.flaky)
  })
})
