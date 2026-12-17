import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } })
  render(
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function healthyResponse() {
  return Response.json({ status: 'ok', version: '0.1.0' })
}

test('shows the API version when the health check returns 200', async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(healthyResponse())
  vi.stubGlobal('fetch', fetchMock)
  renderApp()

  expect(screen.getByText('Checking API...')).toBeInTheDocument()
  expect(await screen.findByText('API online · v0.1.0')).toBeInTheDocument()
  expect(fetchMock).toHaveBeenCalledWith('/api/health')
})

test('shows API offline on failure and lets the user retry', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(healthyResponse())
  vi.stubGlobal('fetch', fetchMock)
  renderApp()

  expect(await screen.findByText('API offline')).toBeInTheDocument()
  const retry = screen.getByRole('button', { name: 'Retry' })
  expect(retry).toBeEnabled()
  fireEvent.click(retry)
  expect(await screen.findByText('API online · v0.1.0')).toBeInTheDocument()
  expect(fetchMock).toHaveBeenCalledTimes(2)
})
