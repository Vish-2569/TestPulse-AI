import { expect, test } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test('a weak AI analysis says to check before acting and explains the warning', async ({ page }) => {
  const app = new TestPulse(page)
  await app.openGroup(SEED.groups.babel)
  const analysis = page.getByRole('region', { name: 'Analysis' })
  await expect(analysis).toContainText('The babel package is not installed in the test environment.')
  await expect(analysis).toContainText('Check before acting')
  await expect(analysis.getByRole('list', { name: 'Warnings' })).toHaveText(
    'Mentions requirements-dev.txt, which is not in the evidence',
  )
  await expect(analysis).not.toContainText('Evidence checked')
  await expect(analysis).toContainText('AI-generated — verify before acting')
})
