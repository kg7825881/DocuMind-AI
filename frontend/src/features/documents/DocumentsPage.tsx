import { useMutation } from '@tanstack/react-query'
import { useDeferredValue, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { useCollections, useIsAdmin } from '../../app/queries.ts'
import { Button, ButtonLink } from '../../ui/Button.tsx'
import { SelectField, TextField } from '../../ui/Field.tsx'
import { formatDate, formatType, mediaTypes } from '../../ui/format.ts'
import { Empty, Problem, Waiting } from '../../ui/Notice.tsx'
import { MoreButton, Page, Table } from '../../ui/Page.tsx'
import { useToast } from '../../ui/toast.tsx'
import { documentsChanged, useDocuments } from './queries.ts'
import { Status } from './Status.tsx'
import { UploadDialog } from './UploadDialog.tsx'

export function DocumentsPage() {
  const isAdmin = useIsAdmin()
  const collections = useCollections()
  // In the address, so that going back from a document returns to the same list.
  const [params, setParams] = useSearchParams()
  const [isUploading, setUploading] = useState(false)
  const read = (name: string) => params.get(name) ?? ''
  const filters = {
    q: useDeferredValue(read('q')).slice(0, 100),
    collection: read('collection'),
    type: read('type'),
    status: isAdmin ? read('status') : '',
  }
  const query = useDocuments(filters)
  const documents = query.data?.pages.flatMap((page) => page.items) ?? []
  const isFiltered = Object.values(filters).some(Boolean)
  const names = new Map(collections.data?.map(({ id, name }) => [id, name]))

  function set(name: string, value: string) {
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        if (value) next.set(name, value)
        else next.delete(name)
        return next
      },
      { replace: true },
    )
  }

  return (
    <Page
      title="Documents"
      actions={
        isAdmin &&
        collections.data &&
        collections.data.length > 0 && (
          <Button variant="primary" onClick={() => setUploading(true)}>
            Upload documents
          </Button>
        )
      }
    >
      <search className="mb-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <TextField
          label="Search titles"
          type="search"
          value={read('q')}
          maxLength={100}
          onChange={(event) => set('q', event.target.value)}
        />
        <SelectField
          label="Collection"
          value={filters.collection}
          onChange={(event) => set('collection', event.target.value)}
        >
          <option value="">All</option>
          {collections.data?.map(({ id, name }) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </SelectField>
        <SelectField
          label="Type"
          value={filters.type}
          onChange={(event) => set('type', event.target.value)}
        >
          <option value="">All</option>
          {mediaTypes.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </SelectField>
        {isAdmin && (
          <SelectField
            label="Status"
            value={filters.status}
            onChange={(event) => set('status', event.target.value)}
          >
            <option value="">All</option>
            <option value="active">Ready</option>
            <option value="queued">Waiting</option>
            <option value="processing">Processing</option>
            <option value="failed">Failed</option>
            <option value="deleted">Deleted</option>
          </SelectField>
        )}
      </search>
      {!query.data && <Waiting query={query} what="documents" />}
      {query.data && documents.length === 0 && (
        <NoDocuments
          isFiltered={isFiltered}
          canUpload={isAdmin && (collections.data?.length ?? 0) > 0}
          needsCollection={isAdmin && collections.data?.length === 0}
          onUpload={() => setUploading(true)}
          onClear={() => setParams({}, { replace: true })}
        />
      )}
      {documents.length > 0 && (
        <Table label="Documents">
          <thead>
            <tr>
              <th scope="col">Title</th>
              <th scope="col">Collection</th>
              <th scope="col">Type</th>
              <th scope="col">Updated</th>
              {isAdmin && <th scope="col">Status</th>}
            </tr>
          </thead>
          <tbody>
            {documents.map((document) => (
              <tr key={document.id}>
                <td className="min-w-48 [overflow-wrap:anywhere]">
                  {document.deleted_at ? (
                    document.title
                  ) : (
                    <Link
                      to={`/documents/${document.id}`}
                      className="font-semibold underline decoration-control underline-offset-4 hover:decoration-ink"
                    >
                      {document.title}
                    </Link>
                  )}
                  {document.access_mode === 'restricted' && (
                    <span className="block text-muted">Only chosen people</span>
                  )}
                </td>
                <td>{names.get(document.collection_id) ?? 'Shared with you'}</td>
                <td>{formatType(document.media_type)}</td>
                <td className="whitespace-nowrap">
                  {formatDate(document.updated_at ?? document.created_at)}
                </td>
                {isAdmin && (
                  <td>
                    <Status document={document} />
                    {document.deleted_at && (
                      <Restore id={document.id} purgeAfter={document.purge_after} />
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <MoreButton query={query} />
      {isUploading && collections.data && (
        <UploadDialog
          collections={collections.data}
          initialCollection={filters.collection || (collections.data[0]?.id ?? '')}
          onClose={() => setUploading(false)}
        />
      )}
    </Page>
  )
}

function Restore({ id, purgeAfter }: { id: string; purgeAfter: string | null }) {
  const toast = useToast()
  const restore = useMutation({
    mutationFn: () =>
      api.POST('/api/v1/documents/{document_id}/restore', {
        params: { path: { document_id: id } },
      }),
    onSuccess: async () => {
      toast('Document restored. It is being processed again')
      await documentsChanged()
    },
  })
  return (
    <div>
      {purgeAfter && <p className="text-muted">Erased after {formatDate(purgeAfter)}</p>}
      <Button className="mt-1" disabled={restore.isPending} onClick={() => restore.mutate()}>
        Restore
      </Button>
      {restore.isError && <Problem className="mt-2">{explain(restore.error)}</Problem>}
    </div>
  )
}

function NoDocuments({
  isFiltered,
  canUpload,
  needsCollection,
  onUpload,
  onClear,
}: {
  isFiltered: boolean
  canUpload: boolean
  needsCollection: boolean
  onUpload: () => void
  onClear: () => void
}) {
  if (isFiltered) {
    return (
      <Empty title="No documents match">
        <Button className="mt-3" onClick={onClear}>
          Clear filters
        </Button>
      </Empty>
    )
  }
  if (needsCollection) {
    return (
      <Empty title="Start with a collection">
        <p>Every document belongs to one. It decides who can read what is in it.</p>
        <ButtonLink to="/collections" variant="primary" className="mt-3">
          Create a collection
        </ButtonLink>
      </Empty>
    )
  }
  if (canUpload) {
    return (
      <Empty title="No documents yet">
        <Button variant="primary" className="mt-3" onClick={onUpload}>
          Upload documents
        </Button>
      </Empty>
    )
  }
  return (
    <Empty title="There are no documents for you yet">
      <p>Ask an admin in your organization to give you access to some.</p>
    </Empty>
  )
}
