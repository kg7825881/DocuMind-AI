import { expect, test } from 'vitest'
import { readEvents, type ServerEvent } from './events.ts'

async function read(...pieces: Uint8Array[]): Promise<ServerEvent[]> {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const piece of pieces) controller.enqueue(piece)
      controller.close()
    },
  })
  const events: ServerEvent[] = []
  for await (const event of readEvents(stream)) events.push(event)
  return events
}

const text = ': keep-alive\n\nevent: delta\ndata: {"text":"30 € [S1]"}\n\nevent: done\ndata: {}\n\n'
const expected = [
  { name: 'delta', data: { text: '30 € [S1]' } },
  { name: 'done', data: {} },
]

test('events survive any cut, also inside a character', async () => {
  const bytes = new TextEncoder().encode(text)
  for (let cut = 0; cut <= bytes.length; cut++) {
    expect(await read(bytes.slice(0, cut), bytes.slice(cut)), `cut at ${cut}`).toEqual(expected)
  }
})

test('an event that the connection cut off is dropped', async () => {
  const cut = new TextEncoder().encode(text).slice(0, -3)
  expect(await read(cut)).toEqual(expected.slice(0, 1))
})
