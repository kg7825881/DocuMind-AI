import { useSyncExternalStore } from 'react'
import type { Citation, Message } from '../../api/client.ts'
import { readEvents } from '../../api/events.ts'
import { authorizedFetch } from '../../api/session.ts'
import { queryClient } from '../../app/queries.ts'

/**
 * Answers that are arriving now.
 *
 * They live outside the page, so looking something up in a document does not stop the
 * answer. Closing the connection does: that is how the server learns to stop writing.
 */
export interface LiveAnswer {
  question: string
  questionId: string | null
  answerId: string | null
  stage: 'sending' | 'searching' | 'answering'
  text: string
  citations: Citation[]
  /** Finished, but the saved version could not be loaded, so this copy stays. */
  isOver: boolean
}

/** What was learned while an answer arrived, and is not saved with it. */
export interface Note {
  degraded: string[]
  found: FoundSource[]
}

export type FoundSource = Omit<Citation, 'marker' | 'version_no' | 'is_current' | 'quote'>

const live = new Map<string, LiveAnswer>()
const running = new Map<string, AbortController>()
const notes = new Map<string, Note>()
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function changed() {
  for (const listener of listeners) listener()
}

export function useLiveAnswer(conversationId: string): LiveAnswer | undefined {
  return useSyncExternalStore(subscribe, () => live.get(conversationId))
}

export function useNote(answerId: string): Note | undefined {
  return useSyncExternalStore(subscribe, () => notes.get(answerId))
}

export function stopAnswer(conversationId: string) {
  running.get(conversationId)?.abort()
}

export function forgetAnswers() {
  for (const controller of running.values()) controller.abort()
  live.clear()
  running.clear()
  notes.clear()
  changed()
}

/** Resolves once the question is accepted. Rejects if it was refused, saving nothing. */
export async function ask(conversationId: string, question: string): Promise<void> {
  const controller = new AbortController()
  running.set(conversationId, controller)
  live.set(conversationId, {
    question,
    questionId: null,
    answerId: null,
    stage: 'sending',
    text: '',
    citations: [],
    isOver: false,
  })
  changed()
  let response: Response
  try {
    response = await authorizedFetch(
      new Request(`/api/v1/conversations/${conversationId}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({ content: question, client_message_id: crypto.randomUUID() }),
        signal: controller.signal,
      }),
    )
  } catch (error) {
    if (running.get(conversationId) === controller) {
      running.delete(conversationId)
      live.delete(conversationId)
      changed()
    }
    // If only the reply was lost, the question is there after all.
    void queryClient.invalidateQueries({ queryKey: ['messages', conversationId] })
    throw error
  }
  void follow(conversationId, controller, response)
}

async function follow(conversationId: string, controller: AbortController, response: Response) {
  const isCurrent = () => running.get(conversationId) === controller
  const update = (change: Partial<LiveAnswer>) => {
    const answer = live.get(conversationId)
    if (!answer || !isCurrent()) return
    live.set(conversationId, { ...answer, ...change })
    changed()
  }
  try {
    for await (const { name, data } of readEvents(response.body ?? new ReadableStream())) {
      apply(name, data, live.get(conversationId), update)
      // The first question also names the conversation.
      if (name === 'accepted') void queryClient.invalidateQueries({ queryKey: ['conversations'] })
    }
  } catch {
    // Stopped, or the connection was lost. Either way the server saved what there was.
  }
  if (!isCurrent()) return
  const answerId = live.get(conversationId)?.answerId
  const isSaved = await loadSaved(conversationId, answerId ?? null)
  if (!isCurrent()) return
  running.delete(conversationId)
  if (isSaved) live.delete(conversationId)
  else {
    const answer = live.get(conversationId)
    if (answer) live.set(conversationId, { ...answer, isOver: true })
  }
  changed()
}

function apply(
  name: string,
  data: unknown,
  answer: LiveAnswer | undefined,
  update: (change: Partial<LiveAnswer>) => void,
) {
  if (!answer) return
  switch (name) {
    case 'accepted': {
      const ids = data as { question_id: string; answer_id: string }
      return update({ questionId: ids.question_id, answerId: ids.answer_id, stage: 'searching' })
    }
    case 'status':
      return update({ stage: (data as { stage: LiveAnswer['stage'] }).stage })
    case 'delta':
      return update({ text: answer.text + (data as { text: string }).text })
    case 'citation':
      return update({ citations: [...answer.citations, data as Citation] })
    case 'done':
    case 'error': {
      const { degraded = [], sources = [] } = data as {
        degraded?: string[]
        sources?: FoundSource[]
      }
      if (answer.answerId && (degraded.length || sources.length)) {
        notes.set(answer.answerId, { degraded, found: sources })
      }
    }
  }
}

/** Fetch the saved answer. After a stop, the server may need a moment to save it. */
async function loadSaved(conversationId: string, answerId: string | null): Promise<boolean> {
  const queryKey = ['messages', conversationId]
  for (let attempt = 1; ; attempt++) {
    await queryClient.invalidateQueries({ queryKey })
    const state = queryClient.getQueryState<{ pages: { items: Message[] }[] }>(queryKey)
    if (state?.status === 'error' || state?.fetchStatus === 'paused') return false
    const saved = state?.data?.pages[0]?.items.find((message) => message.id === answerId)
    if (saved?.status !== 'streaming' || attempt === 5) return true
    await new Promise((resolve) => setTimeout(resolve, 200 * attempt))
  }
}
