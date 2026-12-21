import { spawn } from 'node:child_process'
import { BACKEND_DIR, backendPython } from './support/env'

const READY = 'E2E_SEEDED'

/**
 * Before every run: take the E2E run lock, reset the database, apply migrations and seed it.
 * `seed_e2e --hold` keeps the lock until we close its stdin in the teardown below. If Playwright
 * crashes, the pipe closes, the process exits and PostgreSQL releases the lock.
 */
export default async function globalSetup(): Promise<() => Promise<void>> {
  const seed = spawn(backendPython(), ['-m', 'scripts.seed_e2e', '--hold'], {
    cwd: BACKEND_DIR,
    stdio: ['pipe', 'pipe', 'pipe'],
  })
  let stderr = ''
  seed.stderr.on('data', (chunk: Buffer) => {
    stderr += chunk.toString()
    process.stderr.write(chunk)
  })

  await new Promise<void>((resolve, reject) => {
    let stdout = ''
    seed.stdout.on('data', (chunk: Buffer) => {
      stdout += chunk.toString()
      process.stdout.write(chunk)
      if (stdout.includes(READY)) resolve()
    })
    seed.on('error', reject)
    seed.on('exit', (code) => {
      const unreachable = stderr.split('\n').find((line) => line.startsWith('Cannot reach PostgreSQL'))
      const message = stderr.includes('Another E2E run is in progress')
        ? 'Another E2E run is in progress'
        : (unreachable?.trim() ?? `seed_e2e exited with code ${code}`)
      reject(new Error(message))
    })
  })

  return async () => {
    if (seed.exitCode !== null) return
    const exited = new Promise((resolve) => seed.once('exit', resolve))
    seed.stdin.end()
    await exited
  }
}
