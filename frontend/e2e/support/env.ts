import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

/** Ports and paths shared by playwright.config.ts and the global setup. */
export const BACKEND_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../backend')
export const API_PORT = Number(process.env.E2E_API_PORT ?? 8011)
export const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 3011)
export const API_URL = `http://127.0.0.1:${API_PORT}`
export const WEB_URL = `http://127.0.0.1:${WEB_PORT}`

/** E2E_PYTHON, else the backend virtualenv (Windows or POSIX layout), else `python` on PATH (CI). */
export function backendPython(): string {
  if (process.env.E2E_PYTHON) return process.env.E2E_PYTHON
  const candidates = [path.join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe'), path.join(BACKEND_DIR, '.venv', 'bin', 'python')]
  return candidates.find((candidate) => existsSync(candidate)) ?? 'python'
}
