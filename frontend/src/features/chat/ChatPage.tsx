import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import { api, body, type Message, paged } from '../../api/client.ts'
import { ApiError, explain } from '../../api/errors.ts'
import { queryClient, useCollections, useIsAdmin } from '../../app/queries.ts'
import { Button, ButtonLink } from '../../ui/Button.tsx'
import { ConfirmDialog, Dialog } from '../../ui/Dialog.tsx'
import { TextField } from '../../ui/Field.tsx'
import { Empty, Problem, Waiting } from '../../ui/Notice.tsx'
import { MoreButton, Page } from '../../ui/Page.tsx'
import { ask, stopAnswer, useLiveAnswer } from './answers.ts'
import { Composer } from './Composer.tsx'
import { LiveExchange, SavedExchange } from './Exchange.tsx'
import { SourcePane } from './Sources.tsx'

export function ChatPage() {
  const { conversationId } = useParams()
  // A key, so that nothing typed or opened carries over to another conversation.
  return conversationId ? <Conversation key={conversationId} id={conversationId} /> : <Start />
}

const isAbort = (error: unknown) => error instanceof DOMException && error.name === 'AbortError'

function Start() {
  const navigate = useNavigate()
  const isAdmin = useIsAdmin()
  const collections = useCollections()
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set())
  const [error, setError] = useState<unknown>(null)
  const anything = useQuery({
    queryKey: ['documents', 'any'],
    queryFn: () => body(api.GET('/api/v1/documents', { params: { query: { limit: 1 } } })),
  })

  async function start(question: string) {
    setError(null)
    let id: string | undefined
    try {
      const conversation = await body(
        api.POST('/api/v1/conversations', { body: { title: '', collection_ids: [...chosen] } }),
      )
      id = conversation.id
      await ask(id, question)
    } catch (reason) {
      // An empty conversation would only be clutter.
      if (id) {
        const path = { conversation_id: id }
        api
          .DELETE('/api/v1/conversations/{conversation_id}', { params: { path } })
          .catch(() => undefined)
      }
      if (!isAbort(reason)) setError(reason)
      throw reason
    }
    await navigate(`/chat/${id}`)
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-4 pt-[12vh] pb-10 sm:px-8">
      <title>Ask a question | DocuMind</title>
      <h1 className="text-4xl font-bold">What do you need to know?</h1>
      <p className="mt-3 mb-6 max-w-prose text-muted">
        Answers come only from documents you can open, and show the passage they are based on.
      </p>
      {anything.data?.items.length === 0 ? (
        <Empty title="There are no documents for you yet">
          {isAdmin ? (
            <ButtonLink to="/documents" variant="primary" className="mt-3">
              Add documents
            </ButtonLink>
          ) : (
            <p>Ask an admin in your organization to give you access to some.</p>
          )}
        </Empty>
      ) : (
        <>
          <Composer label="Ask a question" onAsk={start} autoFocus />
          {error !== null && <Problem className="mt-4">{explain(error)}</Problem>}
          {(collections.data?.length ?? 0) > 1 && (
            <details className="mt-4">
              <summary className="w-fit py-1">
                {chosen.size === 0
                  ? 'Searching everything you can read'
                  : `Searching ${chosen.size} of ${collections.data?.length} collections`}
              </summary>
              <fieldset className="mt-2 rounded-lg bg-paper p-4">
                <legend className="sr-only">Search only in</legend>
                <p className="mb-2 text-muted">Choose collections to search only those.</p>
                {collections.data?.map((collection) => (
                  <label key={collection.id} className="flex items-baseline gap-2 py-1">
                    <input
                      type="checkbox"
                      checked={chosen.has(collection.id)}
                      onChange={(event) => {
                        const next = new Set(chosen)
                        if (event.target.checked) next.add(collection.id)
                        else next.delete(collection.id)
                        setChosen(next)
                      }}
                    />
                    {collection.name}
                  </label>
                ))}
              </fieldset>
            </details>
          )}
        </>
      )}
    </div>
  )
}

function Conversation({ id }: { id: string }) {
  const path = { conversation_id: id }
  const navigate = useNavigate()
  const live = useLiveAnswer(id)
  const [error, setError] = useState<unknown>(null)
  const [source, setSource] = useState<{ answer: string; marker: number } | null>(null)
  const [dialog, setDialog] = useState<'rename' | 'delete' | null>(null)
  const conversation = useQuery({
    queryKey: ['conversations', id],
    queryFn: () =>
      body(api.GET('/api/v1/conversations/{conversation_id}', { params: { path } })),
  })
  const collections = useCollections()
  const messages = useInfiniteQuery({
    queryKey: ['messages', id],
    queryFn: ({ pageParam }) =>
      body(
        api.GET('/api/v1/conversations/{conversation_id}/messages', {
          params: { path, query: { limit: 30, cursor: pageParam } },
        }),
      ),
    ...paged,
    // Being written in another tab, or just stopped.
    refetchInterval: (query) =>
      query.state.data?.pages[0]?.items.some((m) => m.status === 'streaming') ? 2000 : false,
  })
  const all = messages.data?.pages.flatMap((page) => page.items).reverse() ?? []
  const answers = new Map(all.map((message) => [message.question_id ?? '', message]))
  const isLive = (message: Message) => message.id === live?.questionId
  const questions = all.filter((message) => message.role === 'user' && !isLive(message))
  const isRunning = live !== undefined && !live.isOver

  // Announced only after a question, not when an old conversation is opened.
  const [hasAsked, setHasAsked] = useState(live !== undefined)

  useFollowing(live?.text, all.length > 0 || live !== undefined)

  async function send(question: string) {
    setError(null)
    setSource(null)
    setHasAsked(true)
    try {
      await ask(id, question)
    } catch (reason) {
      if (!isAbort(reason)) setError(reason)
      throw reason
    }
  }

  const citation =
    source &&
    [...all, ...(live ? [{ id: live.answerId ?? 'live', citations: live.citations }] : [])]
      .find((message) => message.id === source.answer)
      ?.citations.find((item) => item.marker === source.marker)

  if (conversation.error instanceof ApiError && conversation.error.status < 500) {
    return (
      <Page title="Conversation not found">
        <p className="mb-4">It was deleted, or it belongs to someone else.</p>
        <ButtonLink to="/">Ask a question</ButtonLink>
      </Page>
    )
  }
  const title = conversation.data?.title || 'Conversation'
  const scope = conversation.data?.collection_ids.map(
    (wanted) => collections.data?.find((c) => c.id === wanted)?.name ?? 'a closed collection',
  )
  return (
    <div className={citation ? 'xl:grid xl:grid-cols-[minmax(0,1fr)_26rem]' : ''}>
      <div className="mx-auto flex min-h-dvh w-full max-w-4xl flex-col px-4 pt-8 sm:px-8">
        <title>{`${title} | DocuMind`}</title>
        <div className="mb-5 flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div className="min-w-0">
            <h1 className="text-2xl font-bold [overflow-wrap:anywhere]">{title}</h1>
            {scope && scope.length > 0 && (
              <p className="text-muted">Searching only in {scope.join(', ')}</p>
            )}
          </div>
          <div className="-ml-2 flex">
            <Button variant="quiet" onClick={() => setDialog('rename')}>
              Rename
            </Button>
            <Button variant="quiet" onClick={() => setDialog('delete')}>
              Delete
            </Button>
          </div>
        </div>
        {!messages.data && <Waiting query={messages} what="the conversation" />}
        {messages.hasNextPage && (
          <div className="mb-4">
            <MoreButton query={messages} />
          </div>
        )}
        <div className="grow space-y-4">
          {questions.map((question, index) => {
            const answer = answers.get(question.id)
            return (
              <SavedExchange
                key={question.id}
                question={question}
                answer={answer}
                onOpen={(marker) => setSource({ answer: answer?.id ?? '', marker })}
                onAskAgain={
                  index === questions.length - 1 && !isRunning
                    ? (text) => void send(text).catch(() => undefined)
                    : null
                }
              />
            )
          })}
          {live && (
            <LiveExchange
              answer={live}
              onOpen={(marker) => setSource({ answer: live.answerId ?? 'live', marker })}
            />
          )}
        </div>
        <p role="status" className="sr-only">
          {live ? { sending: '', searching: 'Searching', answering: 'Writing' }[live.stage] : ''}
          {!live && hasAsked ? 'Answer ready' : ''}
        </p>
        <div className="sticky bottom-0 bg-desk pt-4 pb-5">
          {error !== null && <Problem className="mb-3">{explain(error)}</Problem>}
          <Composer
            label="Ask a follow-up question"
            onAsk={send}
            isRunning={isRunning}
            onStop={() => stopAnswer(id)}
          />
          <p className="mt-2 text-center text-[0.95rem] text-muted">
            Answers can be wrong. Open the source before relying on one.
          </p>
        </div>
      </div>
      {citation && (
        <SourcePane
          key={`${source.answer}-${source.marker}`}
          citation={citation}
          onClose={() => setSource(null)}
        />
      )}
      {dialog === 'rename' && (
        <RenameDialog id={id} title={conversation.data?.title ?? ''} onClose={() => setDialog(null)} />
      )}
      {dialog === 'delete' && (
        <ConfirmDialog
          title="Delete this conversation?"
          action="Delete conversation"
          onConfirm={async () => {
            stopAnswer(id)
            await api.DELETE('/api/v1/conversations/{conversation_id}', { params: { path } })
            await navigate('/')
            queryClient.removeQueries({ queryKey: ['messages', id] })
            queryClient.removeQueries({ queryKey: ['conversations', id] })
            await queryClient.invalidateQueries({ queryKey: ['conversations'] })
          }}
          onClose={() => setDialog(null)}
        >
          <p>Its questions and answers are removed for good.</p>
        </ConfirmDialog>
      )}
    </div>
  )
}

function RenameDialog({ id, title, onClose }: { id: string; title: string; onClose: () => void }) {
  const [error, setError] = useState<unknown>(null)
  return (
    <Dialog title="Rename conversation" onClose={onClose}>
      <form
        className="space-y-4"
        onSubmit={async (event) => {
          event.preventDefault()
          const next = String(new FormData(event.currentTarget).get('title'))
          try {
            await api.PATCH('/api/v1/conversations/{conversation_id}', {
              params: { path: { conversation_id: id } },
              body: { title: next },
            })
            await queryClient.invalidateQueries({ queryKey: ['conversations'] })
            onClose()
          } catch (reason) {
            setError(reason)
          }
        }}
      >
        <TextField label="Name" name="title" defaultValue={title} maxLength={200} required />
        {error !== null && <Problem>{explain(error)}</Problem>}
        <Button type="submit" variant="primary">
          Save name
        </Button>
      </form>
    </Dialog>
  )
}

/** Keeps the newest text in view, unless the person has scrolled up to read. */
function useFollowing(text: string | undefined, isLoaded: boolean) {
  const isAtEnd = useRef(true)
  useEffect(() => {
    const note = () => {
      isAtEnd.current =
        window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 80
    }
    window.addEventListener('scroll', note, { passive: true })
    return () => window.removeEventListener('scroll', note)
  }, [])
  // The end of the conversation is what someone returning to it wants to see, and a new
  // question always comes into view.
  const isAsking = text === ''
  useEffect(() => {
    if (isLoaded || isAsking) window.scrollTo(0, document.documentElement.scrollHeight)
  }, [isLoaded, isAsking])
  useEffect(() => {
    if (text && isAtEnd.current) window.scrollTo(0, document.documentElement.scrollHeight)
  }, [text])
}
