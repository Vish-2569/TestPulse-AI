import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: '127.0.0.1',
    port: 3000,
    strictPort: true,
    // Playwright writes traces and screenshots here while the dev server runs; don't watch them.
    watch: { ignored: ['**/test-results/**', '**/playwright-report/**'] },
    // E2E runs point the proxy at the E2E API (playwright.config.ts sets API_PROXY_TARGET).
    // changeOrigin false keeps the browser's Host header, so the API's same-origin check (Origin
    // vs Host) passes for the dashboard itself, like behind nginx in production.
    proxy: {
      '/api': { target: process.env.API_PROXY_TARGET ?? 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['src/test/setup.ts'],
    // Playwright specs (e2e/) run in a real browser through `npm run e2e`, not in Vitest.
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
