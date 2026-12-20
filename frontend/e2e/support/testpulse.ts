import { expect, type Page } from '@playwright/test'

/** Navigation only: assertions live in the specs. */
export class TestPulse {
  private repoPath = ''

  constructor(readonly page: Page) {}

  /** Open "/" and wait for the redirect to the seeded repository. */
  async open(): Promise<void> {
    await this.page.goto('/')
    await expect(this.page).toHaveURL(/\/repos\/\d+$/)
    this.repoPath = new URL(this.page.url()).pathname
  }

  private async path(suffix: string): Promise<string> {
    if (!this.repoPath) await this.open()
    return `${this.repoPath}${suffix}`
  }

  async overview(query = ''): Promise<void> {
    await this.page.goto(await this.path(query))
  }

  async failures(query = ''): Promise<void> {
    await this.page.goto(await this.path(`/failures${query}`))
  }

  async flakyTests(): Promise<void> {
    await this.page.goto(await this.path('/flaky'))
  }

  async runs(): Promise<void> {
    await this.page.goto(await this.path('/runs'))
  }

  /** Client-side navigation through the header tabs (no page reload). */
  async tab(name: 'Overview' | 'Failures' | 'Flaky tests' | 'Runs'): Promise<void> {
    await this.page.getByRole('navigation', { name: 'Repository sections' }).getByRole('link', { name }).click()
  }

  async openGroup(title: string | RegExp, status: 'open' | 'resolved' | 'all' = 'open'): Promise<void> {
    await this.failures(status === 'open' ? '' : `?status=${status}`)
    await this.page.getByRole('list', { name: 'Failure groups' }).getByRole('link', { name: title }).click()
    await expect(this.page).toHaveURL(/\/failures\/\d+$/)
  }

  async openRun(runNumber: number): Promise<void> {
    await this.runs()
    await this.page.getByRole('link', { name: `#${runNumber} CI`, exact: true }).click()
    await expect(this.page).toHaveURL(/\/runs\/\d+$/)
  }

  async openFlakyTest(name: string): Promise<void> {
    await this.flakyTests()
    await this.page.getByRole('link', { name, exact: true }).click()
    await expect(this.page).toHaveURL(/\/tests\/\d+$/)
  }
}
