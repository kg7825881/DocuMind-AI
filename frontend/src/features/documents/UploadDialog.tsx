import { type DragEvent, useEffect, useId, useRef, useState } from 'react'
import type { Collection } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { upload } from '../../api/upload.ts'
import { Button } from '../../ui/Button.tsx'
import { Dialog } from '../../ui/Dialog.tsx'
import { SelectField } from '../../ui/Field.tsx'
import { count, formatSize } from '../../ui/format.ts'
import { documentsChanged } from './queries.ts'

export const ACCEPT = '.pdf,.docx,.csv,.txt,.md,.markdown'
const AT_ONCE = 2

interface Item {
  // Also identifies the upload to the server, so trying again never adds a file twice.
  key: string
  file: File
  state: 'waiting' | 'sending' | 'sent' | 'failed'
  share: number
  error?: string
}

/** Sends each file on its own, so that one bad file does not hold back the others. */
export function UploadDialog({
  collections,
  initialCollection,
  onClose,
}: {
  collections: Collection[]
  initialCollection: string
  onClose: () => void
}) {
  const [items, setItems] = useState<Item[]>([])
  const [collection, setCollection] = useState(initialCollection)
  const [isRestricted, setRestricted] = useState(false)
  const [isOver, setOver] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const inputId = useId()
  const leaving = useRef(new AbortController())
  useEffect(() => {
    const controller = new AbortController()
    leaving.current = controller
    return () => controller.abort()
  }, [])

  const change = (key: string, next: Partial<Item>) =>
    setItems((all) => all.map((item) => (item.key === key ? { ...item, ...next } : item)))
  function add(files: FileList | null) {
    // Read now, not inside setItems: React may run that later, when the browser has already
    // emptied the list.
    const added = Array.from(files ?? [], (file): Item => ({
      key: crypto.randomUUID(),
      file,
      state: 'waiting',
      share: 0,
    }))
    setItems((all) => [...all, ...added])
  }

  const pending = items.filter((item) => item.state === 'waiting' || item.state === 'failed')
  const isSending = items.some((item) => item.state === 'sending')
  const sent = items.filter((item) => item.state === 'sent').length

  async function sendAll() {
    const queue = [...pending]
    for (const { key } of queue) change(key, { state: 'sending', share: 0, error: undefined })
    async function sender() {
      for (let item = queue.shift(); item; item = queue.shift()) {
        const { key, file } = item
        const form = new FormData()
        form.set('collection_id', collection)
        form.set('access_mode', isRestricted ? 'restricted' : 'inherit')
        form.set('file', file)
        try {
          await upload('/documents', form, {
            key,
            signal: leaving.current.signal,
            onProgress: (share) => change(key, { share }),
          })
          change(key, { state: 'sent' })
        } catch (error) {
          change(key, { state: 'failed', error: explain(error) })
        }
      }
    }
    await Promise.all(Array.from({ length: AT_ONCE }, sender))
    await documentsChanged()
  }

  function drop(event: DragEvent) {
    event.preventDefault()
    setOver(false)
    add(event.dataTransfer.files)
  }

  return (
    <Dialog title="Upload documents" onClose={onClose}>
      <div className="space-y-5">
        <SelectField
          label="Collection"
          value={collection}
          disabled={isSending}
          onChange={(event) => setCollection(event.target.value)}
        >
          {collections.map(({ id, name }) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </SelectField>
        <label className="flex items-baseline gap-2">
          <input
            type="checkbox"
            checked={isRestricted}
            disabled={isSending}
            onChange={(event) => setRestricted(event.target.checked)}
          />
          <span>
            Keep closed to everyone except admins
            <span className="block text-muted">
              You can choose people on the document’s page afterwards.
            </span>
          </span>
        </label>
        <div
          onDragOver={(event) => {
            event.preventDefault()
            setOver(true)
          }}
          onDragLeave={() => setOver(false)}
          onDrop={drop}
          className={`rounded-lg border-2 border-dashed p-6 text-center ${isOver ? 'border-ink bg-desk' : 'border-control'}`}
        >
          <label htmlFor={inputId} className="mb-2 block">
            Drop files here, or choose them. PDF, Word, CSV, Markdown or text, up to 50 MB each.
          </label>
          <input
            id={inputId}
            ref={input}
            type="file"
            multiple
            accept={ACCEPT}
            className="max-w-full rounded-md file:mr-3 file:min-h-10 file:rounded-md file:border file:border-solid file:border-control file:bg-paper file:px-4 file:font-semibold"
            onChange={(event) => {
              add(event.target.files)
              event.target.value = '' // so that the same file can be chosen again
            }}
          />
        </div>
        {items.length > 0 && (
          <ul className="divide-y divide-line" aria-label="Files">
            {items.map(({ key, file, state, share, error }) => (
              <li key={key} className="py-2">
                <div className="flex items-baseline justify-between gap-3">
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    {file.name} <span className="text-muted">{formatSize(file.size)}</span>
                  </span>
                  {state === 'sent' && <span className="text-good">Uploaded</span>}
                  {state === 'sending' && <span>{Math.floor(share * 100)}%</span>}
                  {(state === 'waiting' || state === 'failed') && !isSending && (
                    <Button
                      variant="quiet"
                      aria-label={`Remove ${file.name}`}
                      className="-my-2"
                      onClick={() => setItems((all) => all.filter((item) => item.key !== key))}
                    >
                      Remove
                    </Button>
                  )}
                </div>
                {state === 'sending' && (
                  <progress
                    className="mt-1 h-1.5 w-full accent-ink"
                    value={share}
                    aria-label={file.name}
                  />
                )}
                {error && (
                  <p role="alert" className="text-bad">
                    {error}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-center gap-3">
          {(pending.length > 0 || isSending || sent === 0) && (
            <Button
              variant="primary"
              disabled={pending.length === 0 || isSending || !collection}
              onClick={sendAll}
            >
              {isSending
                ? 'Uploading…'
                : pending.length > 0
                  ? `Upload ${count(pending.length, 'file')}`
                  : 'Upload'}
            </Button>
          )}
          {sent > 0 && !isSending && (
            <>
              <Button variant={pending.length ? 'plain' : 'primary'} onClick={onClose}>
                Done
              </Button>
              <p role="status">Files can be searched once they have been processed.</p>
            </>
          )}
        </div>
      </div>
    </Dialog>
  )
}
