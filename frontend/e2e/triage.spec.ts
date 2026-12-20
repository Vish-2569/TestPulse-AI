import { expect, test } from '@playwright/test'
import { SEED } from './support/seed'
import { TestPulse } from './support/testpulse'

test.describe('run triage', () => {
  test('a run that only failed on a known flaky test gets an amber verdict', async ({ page }) => {
    const app = new TestPulse(page)
    await app.openRun(SEED.runs.knownFlakyOnly)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(`#${SEED.runs.knownFlakyOnly}`)
    const verdict = page.getByRole('region', { name: 'Only known flaky failures' })
    await expect(verdict).toHaveAttribute('data-kind', 'all_known_flaky')
    await expect(verdict).toHaveClass(/amber/)
    await expect(verdict).toContainText('known flaky')
    await expect(verdict).toContainText('A re-run will likely pass.')
    const failure = page.getByRole('list', { name: 'Failures' }).getByRole('listitem')
    await expect(failure).toHaveCount(1)
    await expect(failure).toContainText('Known flaky')
    await expect(failure.getByRole('link', { name: SEED.flakyTest })).toBeVisible()
  })

  test('a new failure on a branch run gets a red verdict and leads to its analysis', async ({ page }) => {
    const app = new TestPulse(page)
    await app.openRun(SEED.runs.newFailure)
    const verdict = page.getByRole('region', { name: 'Needs attention' })
    await expect(verdict).toHaveAttribute('data-kind', 'needs_attention')
    await expect(verdict).toHaveClass(/red/)
    await expect(verdict).toContainText('1 new: investigate before merging.')

    const failures = page.getByRole('list', { name: 'Failures' }).getByRole('listitem')
    await expect(failures.first()).toContainText('New')
    await failures.first().getByRole('link', { name: SEED.groups.xss }).click()
    await expect(page).toHaveURL(/\/failures\/\d+$/)

    const analysis = page.getByRole('region', { name: 'Analysis' })
    await expect(analysis).toContainText(`The receipt preview renders ${SEED.xss.img} without escaping it.`)
    await expect(analysis).toContainText('Evidence checked')
    await expect(analysis).toContainText('AI and rules agree')
    const evidence = analysis.getByRole('region', { name: 'Evidence' })
    await expect(evidence).toContainText('From the JUnit failure text')
    await expect(evidence.getByRole('listitem')).toHaveCount(2)
    await expect(evidence.getByRole('listitem').first()).toContainText('L1')
    await expect(evidence.getByRole('listitem').first()).toContainText(SEED.groups.xss)
  })
})
