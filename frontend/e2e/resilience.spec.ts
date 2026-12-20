import { expect, test } from '@playwright/test'
import { TestPulse } from './support/testpulse'

// Only API calls: a "**/api/**" glob would also block the app's own module /src/api/client.ts.
const API_CALLS = (url: URL) => url.pathname.startsWith('/api/')

test('an unreachable API shows an error with Retry, and Retry recovers', async ({ page }) => {
  const app = new TestPulse(page)
  await app.open()
  const repoPath = new URL(page.url()).pathname

  await page.route(API_CALLS, (route) => route.abort('connectionrefused'))
  await page.goto(repoPath)
  const error = page.getByRole('alert')
  await expect(error).toContainText('Could not load repositories')
  await expect(page.getByText('API offline')).toBeVisible()

  await page.unroute(API_CALLS)
  await error.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByRole('region', { name: 'Run success rate', exact: true })).toContainText('50%')
  await expect(page.getByRole('alert')).toHaveCount(0)
})
