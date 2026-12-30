import { useInfiniteQuery, useMutation, useQuery } from '@tanstack/react-query'
import { type ChangeEvent, type FormEvent, useId, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import { api, body, type Collection, type Document, paged, type Version } from '../../api/client.ts'
import { ApiError, explain } from '../../api/errors.ts'
import { upload } from '../../api/upload.ts'
import { queryClient, useCollections, useIsAdmin } from '../../app/queries.ts'
import { Button, ButtonLink } from '../../ui/Button.tsx'
import { ConfirmDialog, Dialog } from '../../ui/Dialog.tsx'
import { SelectField, TextField } from '../../ui/Field.tsx'
import { count, formatPlace, formatSize, formatTime, formatType } from '../../ui/format.ts'
import { Problem, Waiting } from '../../ui/Notice.tsx'
import { MoreButton, Page, Section, Table } from '../../ui/Page.tsx'
import { useToast } from '../../ui/toast.tsx'
import { PeoplePicker } from '../people/PeoplePicker.tsx'
import { documentsChanged, useDocument } from './queries.ts'
import { Status } from './Status.tsx'
import { ACCEPT } from './UploadDialog.tsx'

export function DocumentPage() {
  const { documentId = '' } = useParams()
  const isAdmin = useIsAdmin()
  const collections = useCollections()
  const query = useDocument(documentId)
  const navigate = useNavigate()
  const toast = useToast()
  const [dialog, setDialog] = useState<'edit' | 'delete' | null>(null)
  if (!query.data) {
    const isHidden = query.error instanceof ApiError && query.error.status < 500
    return (
      <Page title={isHidden ? 'Document not found' : 'Document'}>
        {isHidden ? (
          <>
            <p className="mb-4">It was deleted, or it is not open to you.</p>
            <ButtonLink to="/documents">All documents</ButtonLink>
          </>
        ) : (
          <Waiting query={query} what="the document" />
        )}
      </Page>
    )
  }
  const document = query.data
  const collection = collections.data?.find(({ id }) => id === document.collection_id)
  const failed = document.latest_version?.status === 'failed' ? document.latest_version : null
  return (
    <Page
      title={document.title}
      actions={
        <>
          {document.active_version !== null && (
            <ButtonLink to={`/documents/${document.id}/file`} variant="primary">
              Open file
            </ButtonLink>
          )}
          {!isAdmin && (
            <ButtonLink to={`/?document=${document.id}`}>Ask about this document</ButtonLink>
          )}
          {isAdmin && (
            <>
              <Button onClick={() => setDialog('edit')}>Edit</Button>
              <Button variant="danger" onClick={() => setDialog('delete')}>
                Delete
              </Button>
            </>
          )}
        </>
      }
    >
      {failed && (
        <Problem className="mb-6">
          <p>
            <strong>Version {failed.version_no} could not be processed.</strong>{' '}
            {failed.error_detail}
          </p>
          {document.active_version !== null && (
            <p>People still see version {document.active_version}.</p>
          )}
        </Problem>
      )}
      <dl className="grid max-w-2xl grid-cols-[auto_1fr] gap-x-6 gap-y-1 [&_dd]:[overflow-wrap:anywhere] [&_dt]:text-muted">
        <dt>File</dt>
        <dd>
          {document.filename} ({formatType(document.media_type)}, {formatSize(document.size_bytes ?? 0)})
        </dd>
        <dt>Collection</dt>
        <dd>{collection?.name ?? 'Shared with you directly'}</dd>
        <dt>Updated</dt>
        <dd>{formatTime(document.updated_at ?? document.created_at)}</dd>
        {isAdmin && (
          <>
            <dt>Status</dt>
            <dd>
              <span role="status">
                <Status document={document} />
              </span>
            </dd>
          </>
        )}
      </dl>
      {isAdmin && (
        <div className="mt-10">
          <Versions document={document} />
          <People document={document} visibility={collection?.visibility} />
          {document.active_version !== null && (
            <Passages key={document.active_version} id={document.id} version={document.active_version} />
          )}
        </div>
      )}
      {dialog === 'edit' && <EditDialog document={document} onClose={() => setDialog(null)} />}
      {dialog === 'delete' && (
        <ConfirmDialog
          title={`Delete ${document.title}?`}
          action="Delete document"
          onConfirm={async () => {
            await api.DELETE('/api/v1/documents/{document_id}', {
              params: { path: { document_id: document.id } },
            })
            toast('Document deleted')
            await navigate('/documents')
            queryClient.removeQueries({ queryKey: ['documents', document.id] })
            await documentsChanged()
          }}
          onClose={() => setDialog(null)}
        >
          <p>
            Nobody can find or open it from this moment, and answers that used it are hidden. You can
            restore it for a while from the list of deleted documents.
          </p>
        </ConfirmDialog>
      )}
    </Page>
  )
}

function EditDialog({ document, onClose }: { document: Document; onClose: () => void }) {
  const collections = useCollections()
  const toast = useToast()
  const save = useMutation({
    mutationFn: (values: { title: string; collection_id: string }) =>
      api.PATCH('/api/v1/documents/{document_id}', {
        params: { path: { document_id: document.id } },
        body: values,
      }),
    onSuccess: async () => {
      await documentsChanged()
      toast('Document saved')
      onClose()
    },
  })
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    save.mutate({
      title: String(form.get('title')),
      collection_id: String(form.get('collection')),
    })
  }
  return (
    <Dialog title="Edit document" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <TextField
          label="Title"
          name="title"
          defaultValue={document.title}
          maxLength={300}
          hint="Search uses a new title from the next version on."
          required
        />
        {collections.data ? (
          <SelectField
            label="Collection"
            name="collection"
            defaultValue={document.collection_id}
            hint="Moving it can change who can read it."
          >
            {collections.data.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </SelectField>
        ) : (
          <Waiting query={collections} what="collections" />
        )}
        {save.isError && <Problem>{explain(save.error)}</Problem>}
        <Button type="submit" variant="primary" disabled={save.isPending || !collections.data}>
          Save document
        </Button>
      </form>
    </Dialog>
  )
}

const statusNames: Record<Version['status'], string> = {
  queued: 'Waiting',
  processing: 'Processing',
  active: 'In use',
  superseded: 'Replaced',
  failed: 'Failed',
}

function Versions({ document }: { document: Document }) {
  const latest = document.latest_version
  const versions = useQuery({
    // Read again whenever the newest version moves on.
    queryKey: ['documents', document.id, 'versions', latest?.version_no, latest?.status],
    queryFn: () =>
      body(
        api.GET('/api/v1/documents/{document_id}/versions', {
          params: { path: { document_id: document.id } },
        }),
      ),
    placeholderData: (previous) => previous,
  })
  const toast = useToast()
  const act = useMutation({
    mutationFn: ({ version, action }: { version: number; action: 'retry' | 'restore' }) => {
      const params = { path: { document_id: document.id, version_no: version } }
      return action === 'retry'
        ? api.POST('/api/v1/documents/{document_id}/versions/{version_no}/retry', { params })
        : api.POST('/api/v1/documents/{document_id}/versions/{version_no}/restore', { params })
    },
    onSuccess: async (_, { action }) => {
      toast(action === 'retry' ? 'Processing again' : 'Restored as a new version')
      await documentsChanged()
    },
  })
  return (
    <Section title="Versions" actions={<Replace id={document.id} />}>
      {act.isError && <Problem className="mb-3">{explain(act.error)}</Problem>}
      {!versions.data && <Waiting query={versions} what="versions" />}
      {versions.data && (
        <Table label="Versions">
          <thead>
            <tr>
              <th scope="col">Version</th>
              <th scope="col">File</th>
              <th scope="col">Uploaded</th>
              <th scope="col">Status</th>
              <th scope="col">Actions</th>
            </tr>
          </thead>
          <tbody>
            {versions.data.map((version) => (
              <tr key={version.version_no}>
                <th scope="row" className="font-normal">
                  {version.version_no}
                </th>
                <td className="[overflow-wrap:anywhere]">
                  {version.filename}
                  <span className="block text-muted">
                    {[
                      formatSize(version.size_bytes),
                      version.page_count && count(version.page_count, 'page'),
                      version.chunk_count && count(version.chunk_count, 'passage'),
                    ]
                      .filter(Boolean)
                      .join(', ')}
                  </span>
                </td>
                <td className="whitespace-nowrap">{formatTime(version.created_at)}</td>
                <td>{statusNames[version.status]}</td>
                <td>
                  {version.status === 'failed' && (
                    <Button
                      variant="quiet"
                      className="-ml-2"
                      disabled={act.isPending}
                      onClick={() => act.mutate({ version: version.version_no, action: 'retry' })}
                    >
                      Try again
                    </Button>
                  )}
                  {version.status === 'superseded' && (
                    <Button
                      variant="quiet"
                      className="-ml-2"
                      disabled={act.isPending}
                      onClick={() => act.mutate({ version: version.version_no, action: 'restore' })}
                    >
                      Use this version
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Section>
  )
}

/** Uploads a new file for this document as soon as it is chosen. */
function Replace({ id }: { id: string }) {
  const inputId = useId()
  const toast = useToast()
  const [share, setShare] = useState(0)
  const replace = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData()
      form.set('file', file)
      setShare(0)
      return upload(`/documents/${id}/versions`, form, {
        key: crypto.randomUUID(),
        signal: new AbortController().signal,
        onProgress: setShare,
      })
    },
    onSuccess: async () => {
      toast('New version uploaded. The old one stays in use until it is ready')
      await documentsChanged()
    },
  })
  function choose(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (file) replace.mutate(file)
  }
  return (
    <div>
      <input
        id={inputId}
        type="file"
        accept={ACCEPT}
        className="peer sr-only"
        disabled={replace.isPending}
        onChange={choose}
      />
      <label
        htmlFor={inputId}
        className="inline-flex min-h-10 cursor-pointer items-center rounded-md border border-control bg-paper px-4 font-semibold hover:bg-desk peer-focus-visible:outline-3 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-ink"
      >
        {replace.isPending ? `Uploading ${Math.floor(share * 100)}%` : 'Upload new version'}
      </label>
      {replace.isError && <Problem className="mt-2">{explain(replace.error)}</Problem>}
    </div>
  )
}

function People({
  document,
  visibility,
}: {
  document: Document
  visibility: Collection['visibility'] | undefined
}) {
  const [isEditing, setEditing] = useState(false)
  const path = { document_id: document.id }
  const grants = useQuery({
    queryKey: ['documents', document.id, 'grants'],
    queryFn: () => body(api.GET('/api/v1/documents/{document_id}/grants', { params: { path } })),
  })
  return (
    <Section
      title="Who can read it"
      actions={
        <Button disabled={!grants.data} onClick={() => setEditing(true)}>
          Change access
        </Button>
      }
    >
      {grants.data ? (
        <p className="max-w-prose">
          {document.access_mode === 'restricted'
            ? 'Only people chosen here'
            : visibility === 'organization'
              ? 'Everyone in the organization'
              : 'People who can read its collection, and people chosen here'}
          {visibility !== 'organization' || document.access_mode === 'restricted'
            ? `: ${grants.data.user_ids.length ? count(grants.data.user_ids.length, 'person', 'people') : 'nobody yet'}. Admins can always read it.`
            : '.'}
        </p>
      ) : (
        <Waiting query={grants} what="access" />
      )}
      {isEditing && grants.data && (
        <AccessDialog
          document={document}
          granted={grants.data.user_ids}
          onClose={() => setEditing(false)}
        />
      )}
    </Section>
  )
}

function AccessDialog({
  document,
  granted,
  onClose,
}: {
  document: Document
  granted: string[]
  onClose: () => void
}) {
  const toast = useToast()
  const [mode, setMode] = useState(document.access_mode)
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set(granted))
  const save = useMutation({
    mutationFn: async () => {
      const params = { path: { document_id: document.id } }
      await api.PUT('/api/v1/documents/{document_id}/grants', {
        params,
        body: { user_ids: [...chosen] },
      })
      await api.PATCH('/api/v1/documents/{document_id}', { params, body: { access_mode: mode } })
    },
    onSuccess: () => {
      toast('Access changed')
      onClose()
    },
    onSettled: documentsChanged,
  })
  return (
    <Dialog title="Change access" onClose={onClose}>
      <form
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault()
          save.mutate()
        }}
      >
        <fieldset>
          <legend className="font-semibold">Start from</legend>
          {(
            [
              ['inherit', 'Everyone who can read its collection'],
              ['restricted', 'Nobody'],
            ] as const
          ).map(([value, label]) => (
            <label key={value} className="flex items-baseline gap-2 py-1">
              <input
                type="radio"
                name="mode"
                checked={mode === value}
                onChange={() => setMode(value)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        <PeoplePicker chosen={chosen} onChange={setChosen} />
        {save.isError && <Problem>{explain(save.error)}</Problem>}
        <Button type="submit" variant="primary" disabled={save.isPending}>
          Save access
        </Button>
      </form>
    </Dialog>
  )
}

/** What was read from the file. If it is garbled here, answers will be poor. */
function Passages({ id, version }: { id: string; version: number }) {
  const [isOpen, setOpen] = useState(false)
  const query = useInfiniteQuery({
    queryKey: ['documents', id, 'passages', version],
    queryFn: ({ pageParam }) =>
      body(
        api.GET('/api/v1/documents/{document_id}/versions/{version_no}/preview', {
          params: {
            path: { document_id: id, version_no: version },
            query: { limit: 20, cursor: pageParam },
          },
        }),
      ),
    ...paged,
    enabled: isOpen,
  })
  const passages = query.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <Section title="What was read from the file">
      <p className="mb-3 max-w-prose">
        Answers are based on these passages. Check them if answers about this document are poor.
      </p>
      {!isOpen && <Button onClick={() => setOpen(true)}>Show passages</Button>}
      {isOpen && !query.data && <Waiting query={query} what="passages" />}
      <ol className="space-y-3">
        {passages.map((passage) => (
          <li key={passage.id} className="rounded-lg bg-paper p-4">
            <p className="text-muted">{formatPlace(passage)}</p>
            <p className="mt-1 max-w-[80ch] whitespace-pre-wrap [overflow-wrap:anywhere]">
              {passage.content}
            </p>
          </li>
        ))}
      </ol>
      <MoreButton query={query} />
    </Section>
  )
}
