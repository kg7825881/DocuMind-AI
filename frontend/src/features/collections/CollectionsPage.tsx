import { useQuery } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { Link } from 'react-router'
import { api, body, type Collection } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { queryClient, useCollections } from '../../app/queries.ts'
import { Button } from '../../ui/Button.tsx'
import { ConfirmDialog, Dialog } from '../../ui/Dialog.tsx'
import { TextField } from '../../ui/Field.tsx'
import { Empty, Problem, Waiting } from '../../ui/Notice.tsx'
import { Page } from '../../ui/Page.tsx'
import { useToast } from '../../ui/toast.tsx'
import { PeoplePicker } from '../people/PeoplePicker.tsx'

type Editing = Collection | 'new' | null

export function CollectionsPage() {
  const query = useCollections()
  const toast = useToast()
  const [editing, setEditing] = useState<Editing>(null)
  const [deleting, setDeleting] = useState<Collection | null>(null)
  return (
    <Page
      title="Collections"
      actions={
        <Button variant="primary" onClick={() => setEditing('new')}>
          New collection
        </Button>
      }
    >
      <p className="mb-6 max-w-prose">
        Every document belongs to a collection, which decides who can read it. A single document can
        be closed further on its own page.
      </p>
      {!query.data && <Waiting query={query} what="collections" />}
      {query.data?.length === 0 && (
        <Empty title="No collections yet">
          <p>Create one for each group of documents that the same people may read.</p>
        </Empty>
      )}
      {query.data && query.data.length > 0 && (
        <ul className="divide-y divide-line rounded-lg bg-paper px-5">
          {query.data.map((collection) => (
            <li key={collection.id} className="flex flex-wrap items-start gap-x-6 gap-y-2 py-4">
              <div className="min-w-60 grow basis-0">
                <h2 className="text-lg font-bold [overflow-wrap:anywhere]">
                  <Link
                    to={`/documents?collection=${collection.id}`}
                    className="underline decoration-control underline-offset-4 hover:decoration-ink"
                  >
                    {collection.name}
                  </Link>
                </h2>
                {collection.description && (
                  <p className="max-w-prose [overflow-wrap:anywhere]">{collection.description}</p>
                )}
                <p className="text-muted">
                  {collection.visibility === 'organization'
                    ? 'Everyone in the organization can read it'
                    : 'Only chosen people can read it'}
                </p>
              </div>
              <div className="-ml-2 flex gap-2">
                <Button
                  variant="quiet"
                  aria-label={`Edit ${collection.name}`}
                  onClick={() => setEditing(collection)}
                >
                  Edit
                </Button>
                <Button
                  variant="quiet"
                  aria-label={`Delete ${collection.name}`}
                  onClick={() => setDeleting(collection)}
                >
                  Delete
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <EditDialog
          collection={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <ConfirmDialog
          title={`Delete ${deleting.name}?`}
          action="Delete collection"
          onConfirm={async () => {
            await api.DELETE('/api/v1/collections/{collection_id}', {
              params: { path: { collection_id: deleting.id } },
            })
            toast('Collection deleted')
            await queryClient.invalidateQueries({ queryKey: ['collections'] })
          }}
          onClose={() => setDeleting(null)}
        >
          <p>Only an empty collection can be deleted. Move or delete its documents first.</p>
        </ConfirmDialog>
      )}
    </Page>
  )
}

function EditDialog({ collection, onClose }: { collection: Collection | null; onClose: () => void }) {
  const grants = useQuery({
    queryKey: ['collections', collection?.id, 'grants'],
    queryFn: () =>
      body(
        api.GET('/api/v1/collections/{collection_id}/grants', {
          params: { path: { collection_id: collection?.id ?? '' } },
        }),
      ),
    enabled: collection !== null,
    // The form below starts from this, so it must be what the server has now.
    staleTime: 0,
    gcTime: 0,
  })
  const title = collection ? `Edit ${collection.name}` : 'New collection'
  return (
    <Dialog title={title} onClose={onClose}>
      {collection && !grants.data ? (
        <Waiting query={grants} what="the collection" />
      ) : (
        <EditForm collection={collection} granted={grants.data?.user_ids ?? []} onClose={onClose} />
      )}
    </Dialog>
  )
}

function EditForm({
  collection,
  granted,
  onClose,
}: {
  collection: Collection | null
  granted: string[]
  onClose: () => void
}) {
  const toast = useToast()
  const [created, setCreated] = useState(collection)
  const [visibility, setVisibility] = useState(collection?.visibility ?? 'restricted')
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set(granted))
  const [error, setError] = useState<unknown>(null)
  const [isBusy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const values = {
      name: String(form.get('name')),
      description: String(form.get('description')),
      visibility,
    }
    setBusy(true)
    setError(null)
    try {
      // People first when it is being closed, so nobody chosen loses access in between.
      const saveGrants = (id: string) =>
        api.PUT('/api/v1/collections/{collection_id}/grants', {
          params: { path: { collection_id: id } },
          body: { user_ids: [...chosen] },
        })
      if (created) {
        await saveGrants(created.id)
        await api.PATCH('/api/v1/collections/{collection_id}', {
          params: { path: { collection_id: created.id } },
          body: values,
        })
      } else {
        const next = await body(api.POST('/api/v1/collections', { body: values }))
        setCreated(next) // so that trying again does not create a second one
        if (chosen.size > 0) await saveGrants(next.id)
      }
      toast(collection ? 'Collection saved' : 'Collection created')
      onClose()
    } catch (reason) {
      setError(reason)
      setBusy(false)
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['collections'] })
    }
  }

  return (
    <form onSubmit={submit} className="space-y-5">
      <TextField
        label="Name"
        name="name"
        defaultValue={collection?.name}
        maxLength={100}
        required
      />
      <TextField
        label="Description (optional)"
        name="description"
        defaultValue={collection?.description}
        maxLength={1000}
      />
      <fieldset>
        <legend className="font-semibold">Who can read it</legend>
        {(
          [
            ['organization', 'Everyone in the organization'],
            ['restricted', 'Only people you choose'],
          ] as const
        ).map(([value, label]) => (
          <label key={value} className="flex items-baseline gap-2 py-1">
            <input
              type="radio"
              name="visibility"
              value={value}
              checked={visibility === value}
              onChange={() => setVisibility(value)}
            />
            {label}
          </label>
        ))}
      </fieldset>
      {visibility === 'restricted' && <PeoplePicker chosen={chosen} onChange={setChosen} />}
      {error !== null && <Problem>{explain(error)}</Problem>}
      <Button type="submit" variant="primary" disabled={isBusy}>
        {collection ? 'Save collection' : 'Create collection'}
      </Button>
    </form>
  )
}
