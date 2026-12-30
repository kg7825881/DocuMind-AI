import { QueryClientProvider, useInfiniteQuery } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import type { Message } from '../../api/client.ts'
import { authorizedFetch } from '../../api/session.ts'
import { paged } from '../../api/client.ts'
import { queryClient } from '../../app/queries.ts'
import { ask, forgetAnswers, stopAnswer, useLiveAnswer } from './answers.ts'

vi.mock('../../api/session.ts', { spy: true })

const send = vi.mocked(authorizedFetch)
let saved: Partial<Message>[]

/** Shows what the chat page would: the live answer, and what is saved. */
function Probe() {
  const live = useLiveAnswer('c1')
  const query = useInfiniteQuery({
    queryKey: ['messages', 'c1'],
    queryFn: async () => ({ items: saved, next_cursor: null }),
    ...paged,
  })
  return (
    <>
      <output aria-label="live">{live ? `${live.stage}: ${live.text}` : 'none'}</output>
      <output aria-label="over">{String(live?.isOver)}</output>
      <output aria-label="saved">{query.data?.pages[0]?.items.map((m) => m.content)}</output>
    </>
  )
}

function answer() {
  const encoder = new TextEncoder()
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (controller = c) })
  const event = (name: string, data: unknown) =>
    controller.enqueue(encoder.encode(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`))
  return { response: new Response(body), event, close: () => controller.close(), fail: () => controller.error(new Error('cut')) }
}

beforeEach(() => {
  saved = []
  forgetAnswers()
  queryClient.clear()
  render(
    <QueryClientProvider client={queryClient}>
      <Probe />
    </QueryClientProvider>,
  )
})

const live = () => screen.getByLabelText('live')

test('an answer grows, and gives way to the saved one', async () => {
  const { response, event, close } = answer()
  send.mockResolvedValue(response)
  await act(() => ask('c1', 'How long?'))
  event('accepted', { question_id: 'q1', answer_id: 'a1' })
  await waitFor(() => expect(live()).toHaveTextContent('searching:'))
  event('status', { stage: 'answering' })
  event('delta', { text: '30 ' })
  event('delta', { text: 'days' })
  await waitFor(() => expect(live()).toHaveTextContent('answering: 30 days'))
  saved = [{ id: 'a1', content: '30 days, saved', status: 'complete' }]
  event('done', {})
  close()
  await waitFor(() => expect(live()).toHaveTextContent('none'))
  expect(screen.getByLabelText('saved')).toHaveTextContent('30 days, saved')
})

test('a refused question leaves nothing behind', async () => {
  send.mockRejectedValue(new Error('busy'))
  await act(() => expect(ask('c1', 'How long?')).rejects.toThrow('busy'))
  expect(live()).toHaveTextContent('none')
})

test('stopping closes the connection, and waits until the answer is saved', async () => {
  const { response, event, fail } = answer()
  send.mockResolvedValue(response)
  await act(() => ask('c1', 'How long?'))
  event('accepted', { question_id: 'q1', answer_id: 'a1' })
  await waitFor(() => expect(live()).toHaveTextContent('searching'))
  saved = [{ id: 'a1', content: '', status: 'streaming' }]
  stopAnswer('c1')
  expect(send.mock.lastCall?.[0].signal.aborted).toBe(true)
  fail()
  await waitFor(() => expect(screen.getByLabelText('saved')).toBeInTheDocument())
  expect(live()).not.toHaveTextContent('none')
  saved = [{ id: 'a1', content: 'half', status: 'cancelled' }]
  await waitFor(() => expect(live()).toHaveTextContent('none'))
  expect(screen.getByLabelText('saved')).toHaveTextContent('half')
})
