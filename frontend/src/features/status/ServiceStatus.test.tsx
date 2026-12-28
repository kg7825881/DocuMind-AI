import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { ServiceStatus } from './ServiceStatus.tsx'

function renderStatus() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ServiceStatus />
    </QueryClientProvider>,
  )
}

test('reports a ready service', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 200 }))
  renderStatus()
  expect(await screen.findByText('Service is ready')).toBeInTheDocument()
})

test('reports a service that answers with an error', async () => {
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', { status: 503 }))
  renderStatus()
  expect(await screen.findByText(/Service is unavailable/)).toBeInTheDocument()
})

test('reports a service that cannot be reached', async () => {
  vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))
  renderStatus()
  expect(await screen.findByText(/Service is unavailable/)).toBeInTheDocument()
})
