import { api, body } from '../../api/client.ts'
import { ask } from './answers.ts'

export const isAbort = (error: unknown) =>
  error instanceof DOMException && error.name === 'AbortError'

/** Saves a new conversation with its first question. Returns its ID. */
export async function startConversation(
  question: string,
  limits: { collection_ids?: string[]; document_ids?: string[] },
): Promise<string> {
  const { id } = await body(
    api.POST('/api/v1/conversations', {
      body: { title: '', collection_ids: [], document_ids: [], ...limits },
    }),
  )
  try {
    await ask(id, question)
  } catch (reason) {
    // An empty conversation would only be clutter.
    api
      .DELETE('/api/v1/conversations/{conversation_id}', {
        params: { path: { conversation_id: id } },
      })
      .catch(() => undefined)
    throw reason
  }
  return id
}
