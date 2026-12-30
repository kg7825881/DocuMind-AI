import { useMutation } from '@tanstack/react-query'
import { type FormEvent, type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import { api, type Message } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { queryClient, useIsAdmin } from '../../app/queries.ts'
import { Button } from '../../ui/Button.tsx'
import { formatPlace } from '../../ui/format.ts'
import { Problem } from '../../ui/Notice.tsx'
import { AnswerText } from './AnswerText.tsx'
import { type LiveAnswer, useNote } from './answers.ts'
import { SourceList } from './Sources.tsx'

/** One question and its answer: on one sheet for admins, as a chat for members. */
function Sheet({ question, children }: { question: string; children: ReactNode }) {
  const isAdmin = useIsAdmin()
  if (!isAdmin) {
    return (
      <article className="pb-4">
        <h2 className="mb-5 ml-auto w-fit max-w-[85%] whitespace-pre-wrap rounded-2xl bg-desk px-4 py-2.5 [overflow-wrap:anywhere]">
          {question}
        </h2>
        {children}
      </article>
    )
  }
  return (
    <article className="rounded-lg bg-paper px-5 py-5 sm:px-7">
      <h2 className="mb-3 max-w-[60ch] whitespace-pre-wrap text-xl font-bold leading-snug [overflow-wrap:anywhere]">
        {question}
      </h2>
      {children}
    </article>
  )
}

const failures: Record<string, string> = {
  model_unavailable: 'The service that writes answers is not responding.',
  model_busy: 'The service that writes answers is busy.',
  model_refused: 'The service that writes answers declined this question. Try wording it differently.',
  answer_timeout: 'The answer took too long.',
  sources_changed: 'A document this answer used was changed or closed to you while it was written.',
  empty_answer: 'The answer came back empty.',
}

const services: Record<string, string> = {
  embedder: 'searching by meaning',
  reranker: 'sorting the results',
}

export function SavedExchange({
  question,
  answer,
  onOpen,
  onAskAgain,
}: {
  question: Message
  answer: Message | undefined
  onOpen: (marker: number) => void
  onAskAgain: ((question: string) => void) | null
}) {
  const note = useNote(answer?.id ?? '')
  if (!answer) return <Sheet question={question.content}>{null}</Sheet>
  const again = onAskAgain && (
    <Button className="mt-4" onClick={() => onAskAgain(question.content)}>
      Ask again
    </Button>
  )
  if (answer.is_redacted) {
    return (
      <Sheet question={question.content}>
        <p className="text-muted">
          This answer is hidden, because you can no longer open a document it used.
        </p>
      </Sheet>
    )
  }
  if (answer.status === 'streaming') {
    return (
      <Sheet question={question.content}>
        <p className="text-muted">This answer is being written in another tab…</p>
      </Sheet>
    )
  }
  return (
    <Sheet question={question.content}>
      {answer.content && (
        <AnswerText text={answer.content} citations={answer.citations} onOpen={onOpen} />
      )}
      {answer.grounding === 'declined' && (
        <p className="mt-2 max-w-prose text-muted">
          Try other words, or check in <Link className="underline" to="/documents">Documents</Link>{' '}
          whether the right file is there.
        </p>
      )}
      {answer.grounding === 'uncited' && (
        <p className="mt-3 max-w-prose font-semibold">
          This answer names no source. Check it before you rely on it.
        </p>
      )}
      {answer.error_code === 'cut_off' && (
        <p className="mt-3">The answer reached its length limit. Ask for the rest.</p>
      )}
      {answer.status === 'cancelled' && (
        <p className="mt-3 text-muted">This answer was stopped before it was finished.</p>
      )}
      {answer.status === 'failed' && (
        <Problem className="mt-3">
          {failures[answer.error_code ?? ''] ?? 'The answer could not be finished.'}
        </Problem>
      )}
      {note && note.found.length > 0 && (
        <div className="mt-4">
          <p>These documents may have the answer:</p>
          <ul className="mt-1 list-disc pl-5">
            {note.found.map((source, index) => (
              <li key={index}>
                <Link className="underline" to={`/documents/${source.document_id}`}>
                  {source.title}
                </Link>
                {formatPlace(source) && `, ${formatPlace(source)}`}
              </li>
            ))}
          </ul>
        </div>
      )}
      {note && note.degraded.length > 0 && answer.status === 'complete' && (
        <p className="mt-3 max-w-prose">
          Part of the search was not working ({note.degraded.map((s) => services[s] ?? s).join(', ')}
          ), so this answer may have missed something.
        </p>
      )}
      <SourceList citations={answer.citations} onOpen={onOpen} />
      {(answer.status === 'cancelled' || answer.status === 'failed') && again}
      {answer.status === 'complete' && <Feedback answer={answer} />}
    </Sheet>
  )
}

const stages = {
  sending: 'Sending your question…',
  searching: 'Searching the documents you can read…',
  answering: 'Writing the answer…',
}

export function LiveExchange({
  answer,
  onOpen,
}: {
  answer: LiveAnswer
  onOpen: (marker: number) => void
}) {
  return (
    <Sheet question={answer.question}>
      {answer.text ? (
        <AnswerText text={answer.text} citations={answer.citations} onOpen={onOpen} />
      ) : (
        !answer.isOver && <p className="text-muted">{stages[answer.stage]}</p>
      )}
      <SourceList citations={answer.citations} onOpen={onOpen} />
      {answer.isOver && (
        <Problem className="mt-4">
          The connection was lost, so this answer may be incomplete. Reload to see what was saved.
        </Problem>
      )}
    </Sheet>
  )
}

function Feedback({ answer }: { answer: Message }) {
  const [isCommenting, setCommenting] = useState(false)
  const rate = useMutation({
    mutationFn: ({ rating, comment = '' }: { rating: 'up' | 'down'; comment?: string }) =>
      api.PUT('/api/v1/messages/{message_id}/feedback', {
        params: { path: { message_id: answer.id } },
        body: { rating, comment },
      }),
    onSuccess: (_, { rating, comment }) => {
      setCommenting(rating === 'down' && comment === undefined)
      return queryClient.invalidateQueries({ queryKey: ['messages'] })
    },
  })

  function comment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = String(new FormData(event.currentTarget).get('comment'))
    rate.mutate({ rating: 'down', comment: text })
  }

  return (
    <div className="mt-5 border-t border-line pt-3">
      <div className="-ml-2 flex flex-wrap items-center gap-2">
        {(['up', 'down'] as const).map((rating) => (
          <Button
            key={rating}
            variant="quiet"
            aria-pressed={answer.rating === rating}
            disabled={rate.isPending}
            onClick={() => rate.mutate({ rating })}
            className="aria-pressed:font-bold aria-pressed:decoration-ink aria-pressed:decoration-2"
          >
            {rating === 'up' ? 'Helpful' : 'Not helpful'}
          </Button>
        ))}
        {answer.rating && !isCommenting && <span className="text-muted">Thanks, noted.</span>}
      </div>
      {isCommenting && (
        <form onSubmit={comment} className="mt-2 max-w-prose">
          <label className="block">
            <span className="font-semibold">What was wrong?</span>
            <span className="block text-muted">
              Admins can read this comment, without your name or your question.
            </span>
            <textarea
              name="comment"
              rows={2}
              maxLength={2000}
              required
              className="mt-1 w-full rounded-md border border-control bg-paper px-3 py-2"
            />
          </label>
          <div className="mt-2 flex gap-3">
            <Button type="submit">Send comment</Button>
            <Button variant="quiet" onClick={() => setCommenting(false)}>
              Skip
            </Button>
          </div>
        </form>
      )}
      {rate.isError && <Problem className="mt-3">{explain(rate.error)}</Problem>}
    </div>
  )
}
