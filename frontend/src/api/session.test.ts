import { beforeEach, expect, test, vi } from 'vitest'

const token = (sub: string, id = '') => `h.${btoa(JSON.stringify({ sub, id }))}.s`
const granted = (value: string) => Response.json({ access_token: value })

// The module keeps the session, so every test starts with a new copy of it.
let session: typeof import('./session.ts')
const calls = vi.fn<(request: Request) => Promise<Response>>()

beforeEach(async () => {
  vi.resetModules()
  calls.mockReset()
  vi.stubGlobal('fetch', (input: Request | string, init?: RequestInit) =>
    calls(input instanceof Request ? input : new Request(new URL(input, 'http://app'), init)),
  )
  session = await import('./session.ts')
})

const pathOf = (request: Request) => new URL(request.url).pathname
const sentToken = (request: Request) => request.headers.get('Authorization')
const get = () => session.authorizedFetch(new Request('http://app/api/v1/documents'))

test('requests at the same time share one refresh', async () => {
  calls.mockImplementation(async (request) =>
    pathOf(request).endsWith('/refresh') ? granted(token('ada')) : Response.json({}),
  )
  await Promise.all([get(), get(), get()])
  expect(calls.mock.calls.filter(([r]) => pathOf(r).endsWith('/refresh'))).toHaveLength(1)
})

test('a refused token is renewed once, and the request sent again', async () => {
  let refreshes = 0
  calls.mockImplementation(async (request) => {
    if (pathOf(request).endsWith('/refresh')) return granted(token('ada', String(++refreshes)))
    const isNew = sentToken(request) === `Bearer ${token('ada', '2')}`
    return isNew ? Response.json({}) : new Response(null, { status: 401 })
  })
  expect((await get()).ok).toBe(true)
  expect(refreshes).toBe(2)
})

test('the session ends if the server no longer accepts it', async () => {
  const ended = vi.fn()
  session.onSessionEnd(ended)
  calls.mockResolvedValue(new Response(null, { status: 401 }))
  await expect(get()).rejects.toThrow()
  expect(ended).toHaveBeenCalledOnce()
})

test('a network failure does not sign anyone out', async () => {
  const ended = vi.fn()
  session.onSessionEnd(ended)
  calls.mockRejectedValue(new TypeError('Failed to fetch'))
  await session.resume()
  expect(ended).not.toHaveBeenCalled()
})

test('nothing stays on screen when the cookie belongs to someone else now', async () => {
  const replace = vi.fn()
  vi.stubGlobal('location', { replace })
  const ended = vi.fn()
  session.onSessionEnd(ended)
  calls.mockResolvedValueOnce(granted(token('ada')))
  await session.currentToken()
  calls.mockResolvedValueOnce(granted(token('max')))
  await session.currentToken(true)
  expect(ended).toHaveBeenCalledOnce()
  expect(replace).toHaveBeenCalledWith('/')
})
