import { type FormEvent, type KeyboardEvent, useState } from 'react'
import { Button } from '../../ui/Button.tsx'

const MAX_LENGTH = 4000

/** Where questions are written. The text comes back if the question is refused. */
export function Composer({
  label,
  onAsk,
  onStop,
  isRunning = false,
  autoFocus = false,
}: {
  label: string
  onAsk: (question: string) => Promise<void>
  onStop?: () => void
  isRunning?: boolean
  autoFocus?: boolean
}) {
  const [text, setText] = useState('')
  const [isSending, setSending] = useState(false)

  async function submit(event?: FormEvent) {
    event?.preventDefault()
    const question = text.trim()
    if (!question || isRunning || isSending) return
    setText('')
    setSending(true)
    try {
      await onAsk(question)
    } catch {
      setText((typed) => typed || question)
    } finally {
      setSending(false)
    }
  }

  function onKeyDown(event: KeyboardEvent) {
    // While composing, Enter confirms a character, for example in Japanese.
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      void submit()
    }
  }

  return (
    <form
      onSubmit={submit}
      className="flex items-end gap-2 rounded-lg border border-control bg-paper p-2 focus-within:outline-3 focus-within:outline-ink"
    >
      <textarea
        aria-label={label}
        placeholder={label}
        value={text}
        rows={1}
        maxLength={MAX_LENGTH}
        // oxlint-disable-next-line jsx-a11y/no-autofocus
        autoFocus={autoFocus}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        className="field-sizing-content max-h-48 min-h-10 grow resize-none bg-transparent px-2 py-2 outline-none placeholder:text-muted"
      />
      {isRunning && onStop ? (
        <Button onClick={onStop}>Stop</Button>
      ) : (
        <Button type="submit" variant="primary" disabled={isSending || !text.trim()}>
          Ask
        </Button>
      )}
    </form>
  )
}
