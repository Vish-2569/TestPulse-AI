import { expect, test } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test('failure text with HTML and script tags renders as text, never as markup', async ({ page }) => {
  const dialogs: string[] = []
  page.on('dialog', async (dialog) => {
    dialogs.push(dialog.message())
    await dialog.dismiss()
  })
  const app = new TestPulse(page)

  async function expectNoInjection() {
    await expect(page.locator('img[src="x"]')).toHaveCount(0)
    await expect(page.locator('[onerror]')).toHaveCount(0)
    await expect(page.locator('script', { hasText: 'alert(1)' })).toHaveCount(0)
  }

  await app.overview()
  await expect(page.getByRole('region', { name: 'Top failure groups' }).getByText(SEED.groups.xss)).toBeVisible()
  await expectNoInjection()

  await app.failures()
  await expect(page.getByRole('link', { name: SEED.groups.xss })).toBeVisible()
  await expectNoInjection()

  await page.getByRole('link', { name: SEED.groups.xss }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(SEED.groups.xss)
  const analysis = page.getByRole('region', { name: 'Analysis' })
  await expect(analysis.getByText(`The receipt preview renders ${SEED.xss.img} without escaping it.`)).toBeVisible()
  await expect(analysis.getByRole('region', { name: 'Evidence' })).toContainText(SEED.xss.script)
  await expectNoInjection()

  await app.openRun(SEED.runs.newFailure)
  await expect(page.getByRole('list', { name: 'Failures' })).toContainText(SEED.xss.img)
  await expectNoInjection()

  expect(dialogs).toEqual([])
})
