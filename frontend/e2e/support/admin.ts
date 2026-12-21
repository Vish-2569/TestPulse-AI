import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { SEED } from './seed'

export const CSRF = { 'X-TestPulse-CSRF': '1' }

/** Sign in through the header dialog, as a person would. */
export async function signIn(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'Admin sign in' }).click()
  const dialog = page.getByRole('dialog', { name: 'Admin sign in' })
  await dialog.getByLabel('Password').fill(SEED.adminPassword)
  await dialog.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Signed in as admin')).toBeVisible()
}

/** Restore data after a test through the API (signs that request context in first). */
export async function reopenGroup(request: APIRequestContext, groupId: string): Promise<void> {
  const login = await request.post('/api/auth/login', { data: { password: SEED.adminPassword }, headers: CSRF })
  expect(login.status()).toBe(200)
  const reopened = await request.patch(`/api/failure-groups/${groupId}`, { data: { status: 'open' }, headers: CSRF })
  expect(reopened.status()).toBe(200)
}
