import { expect, test } from '@playwright/test'
import { reopenGroup, signIn } from './support/admin'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

let groupId: string | null = null

// Restore the seed even if the test fails half-way: the group must end up open.
test.afterEach(async ({ request }) => {
  if (groupId) await reopenGroup(request, groupId)
  groupId = null
})

test('resolving and reopening a group updates the overview without a reload', async ({ page }) => {
  const app = new TestPulse(page)
  await app.open()
  await signIn(page)
  const openTile = page.getByRole('region', { name: 'Open failure groups', exact: true })
  await expect(openTile.getByText('3', { exact: true })).toBeVisible()
  // A marker that only survives client-side navigation.
  await page.evaluate(() => Object.assign(window, { __e2eNoReload: true }))

  await app.tab('Failures')
  await page.getByRole('list', { name: 'Failure groups' }).getByRole('link', { name: SEED.groups.babel }).click()
  await expect(page).toHaveURL(/\/failures\/\d+$/)
  groupId = page.url().split('/').pop() ?? null
  const summary = page.getByRole('region', { name: 'Failure group summary' })
  await expect(summary).toContainText('Open')

  const patches: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'PATCH') patches.push(request.url())
  })

  // Cancel sends nothing.
  await summary.getByRole('button', { name: 'Mark resolved' }).click()
  const dialog = page.getByRole('alertdialog', { name: 'Mark this group resolved?' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()
  await expect(summary).toContainText('Open')
  expect(patches).toEqual([])

  // Confirm resolves.
  await summary.getByRole('button', { name: 'Mark resolved' }).click()
  await dialog.getByRole('button', { name: 'Mark resolved' }).click()
  await expect(dialog).toBeHidden()
  await expect(summary).toContainText('Resolved')
  expect(patches).toHaveLength(1)

  await app.tab('Overview')
  await expect(openTile.getByText('2', { exact: true })).toBeVisible()

  // Reopen from the detail page again (browser back), then the count returns.
  await page.goBack()
  await expect(summary).toContainText('Resolved')
  await summary.getByRole('button', { name: 'Reopen' }).click()
  await page.getByRole('alertdialog', { name: 'Reopen this group?' }).getByRole('button', { name: 'Reopen' }).click()
  await expect(summary).toContainText('Open')
  expect(patches).toHaveLength(2)

  await app.tab('Overview')
  await expect(openTile.getByText('3', { exact: true })).toBeVisible()
  expect(await page.evaluate(() => (window as unknown as { __e2eNoReload?: boolean }).__e2eNoReload)).toBe(true)
})
