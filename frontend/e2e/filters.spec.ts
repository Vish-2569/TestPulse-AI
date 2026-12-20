import { expect, test } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test('failure filters live in the URL: search, tabs, clear, reload and back', async ({ page }) => {
  const app = new TestPulse(page)
  await app.failures()
  const groups = page.getByRole('list', { name: 'Failure groups' }).getByRole('listitem')
  await expect(groups).toHaveCount(3)

  await page.getByLabel('Search').fill('babel')
  await expect(page).toHaveURL(/\?q=babel$/)
  await expect(groups).toHaveCount(1)
  await expect(groups).toContainText(SEED.groups.babel)

  await page.getByRole('button', { name: 'Resolved' }).click()
  await expect(page).toHaveURL(/\?q=babel&status=resolved$/)
  await expect(page.getByRole('heading', { name: 'No failure groups match these filters' })).toBeVisible()

  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(page).toHaveURL(/\?status=resolved$/)
  await expect(groups).toHaveCount(1)
  await expect(groups).toContainText(SEED.groups.resolved)

  await page.reload()
  await expect(page.getByRole('button', { name: 'Resolved' })).toHaveAttribute('aria-pressed', 'true')
  await expect(groups).toContainText(SEED.groups.resolved)

  await page.goBack()
  await expect(page).toHaveURL(/\?q=babel&status=resolved$/)
  await expect(page.getByLabel('Search')).toHaveValue('babel')
  await expect(page.getByRole('heading', { name: 'No failure groups match these filters' })).toBeVisible()

  await page.goBack()
  await expect(page).toHaveURL(/\?q=babel$/)
  await expect(page.getByRole('button', { name: 'Open' })).toHaveAttribute('aria-pressed', 'true')
  await expect(groups).toHaveCount(1)
})
