import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { api, body } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { Empty, Problem } from '../../ui/Notice.tsx'
import { Composer } from './Composer.tsx'
import { DocumentChoice } from './DocumentChoice.tsx'
import { isAbort, startConversation } from './start.ts'

/** A new chat. ``?document=`` chooses documents beforehand. */
export function MemberStart() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [chosen, setChosen] = useState<string[]>(() => params.getAll('document'))
  const [error, setError] = useState<unknown>(null)
  const anything = useQuery({
    queryKey: ['documents', 'any'],
    queryFn: () => body(api.GET('/api/v1/documents', { params: { query: { limit: 1 } } })),
  })

  async function start(question: string) {
    setError(null)
    let id: string
    try {
      id = await startConversation(question, { document_ids: chosen })
    } catch (reason) {
      if (!isAbort(reason)) setError(reason)
      throw reason
    }
    await navigate(`/chat/${id}`)
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-4 pt-[14vh] pb-10 sm:px-8 lg:pt-[28vh]">
      <title>New chat | DocuMind</title>
      <h1 className="mb-6 text-center text-4xl font-bold">What do you need to know?</h1>
      {anything.data?.items.length === 0 ? (
        <Empty title="There are no documents for you yet">
          <p>Ask an admin in your organization to give you access to some.</p>
        </Empty>
      ) : (
        <>
          <Composer
            label="Ask a question"
            onAsk={start}
            autoFocus
            tools={<DocumentChoice chosen={chosen} onChange={setChosen} />}
          />
          {error !== null && <Problem className="mt-4">{explain(error)}</Problem>}
          <p className="mt-4 text-center text-muted">
            Answers come only from documents you can open, and show the passage they are based on.
          </p>
        </>
      )}
    </div>
  )
}
