import { useDeferredValue, useState } from 'react'
import type { Document } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { useCollections } from '../../app/queries.ts'
import { Button } from '../../ui/Button.tsx'
import { Dialog } from '../../ui/Dialog.tsx'
import { TextField } from '../../ui/Field.tsx'
import { count, formatType } from '../../ui/format.ts'
import { Problem, Waiting } from '../../ui/Notice.tsx'
import { MoreButton } from '../../ui/Page.tsx'
import { MOST_CHOSEN, useChosen, useDocuments } from '../documents/queries.ts'

/** Shows what is searched, and opens the list to change it. Nothing chosen means everything. */
export function DocumentChoice({
  chosen,
  onChange,
}: {
  chosen: string[]
  onChange: (ids: string[]) => void | Promise<void>
}) {
  const [isOpen, setOpen] = useState(false)
  const known = useChosen(chosen)
  const only = chosen.length === 1 ? known.data?.[0]?.title : undefined
  return (
    <>
      <button
        type="button"
        aria-haspopup="dialog"
        disabled={!known.data}
        onClick={() => setOpen(true)}
        className="flex min-h-10 min-w-0 items-center gap-2 rounded-md border border-control px-3 hover:bg-desk"
      >
        <span className="sr-only">Search in</span>
        <span className="truncate">
          {chosen.length === 0 ? 'All documents' : (only ?? count(chosen.length, 'document'))}
        </span>
        <svg
          aria-hidden
          viewBox="0 0 12 12"
          className="size-3 shrink-0 fill-none stroke-current stroke-2"
        >
          <path d="M2 4l4 4 4-4" />
        </svg>
      </button>
      {isOpen && known.data && (
        <ChoiceDialog
          initial={known.data.filter(({ id }) => chosen.includes(id))}
          onChange={onChange}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  )
}

function ChoiceDialog({
  initial,
  onChange,
  onClose,
}: {
  initial: Document[]
  onChange: (ids: string[]) => void | Promise<void>
  onClose: () => void
}) {
  const collections = useCollections()
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set(initial.map(({ id }) => id)))
  const [search, setSearch] = useState('')
  const [error, setError] = useState<unknown>(null)
  const q = useDeferredValue(search).trim()
  const query = useDocuments({ q, collection: '', type: '', status: '' })
  const found = query.data?.pages.flatMap((page) => page.items) ?? []
  // Earlier choices come first. Otherwise they could be on a page not loaded yet.
  const first = q ? [] : initial
  const listed = [...first, ...found.filter(({ id }) => !first.some((other) => other.id === id))]
  const names = new Map(collections.data?.map(({ id, name }) => [id, name]))

  async function apply() {
    setError(null)
    try {
      await onChange([...chosen])
      onClose()
    } catch (reason) {
      setError(reason)
    }
  }

  return (
    <Dialog title="Choose documents" onClose={onClose}>
      <p className="mb-4 text-muted">
        Answers use only the documents you choose. Choose none to search all of them.
      </p>
      <TextField
        label="Search titles"
        type="search"
        maxLength={100}
        value={search}
        onChange={(event) => setSearch(event.target.value)}
      />
      <fieldset className="mt-3 max-h-[45dvh] overflow-y-auto rounded-md border border-line p-2">
        <legend className="sr-only">Documents</legend>
        {!query.data && <Waiting query={query} what="documents" />}
        {query.data && listed.length === 0 && (
          <p className="p-2 text-muted">No documents match.</p>
        )}
        {listed.map((document) => (
          <label
            key={document.id}
            className="flex items-baseline gap-3 rounded-md px-2 py-1.5 hover:bg-desk"
          >
            <input
              type="checkbox"
              checked={chosen.has(document.id)}
              disabled={chosen.size >= MOST_CHOSEN && !chosen.has(document.id)}
              onChange={(event) => {
                const next = new Set(chosen)
                if (event.target.checked) next.add(document.id)
                else next.delete(document.id)
                setChosen(next)
              }}
            />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {document.title}{' '}
              <span className="block text-[0.95rem] text-muted">
                {names.get(document.collection_id) ?? 'Shared with you'},{' '}
                {formatType(document.media_type)}
              </span>
            </span>
          </label>
        ))}
        <MoreButton query={query} />
      </fieldset>
      {chosen.size >= MOST_CHOSEN && <p className="mt-2">You can choose up to {MOST_CHOSEN} documents.</p>}
      {error !== null && <Problem className="mt-4">{explain(error)}</Problem>}
      <div className="mt-5 flex flex-wrap gap-3">
        <Button variant="primary" onClick={apply}>
          {chosen.size === 0 ? 'Search all documents' : `Search ${count(chosen.size, 'document')}`}
        </Button>
        {chosen.size > 0 && (
          <Button variant="quiet" onClick={() => setChosen(new Set())}>
            Clear choice
          </Button>
        )}
      </div>
    </Dialog>
  )
}
