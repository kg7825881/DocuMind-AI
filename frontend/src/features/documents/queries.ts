import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, body, type Document, paged, type Version } from '../../api/client.ts'
import { queryClient } from '../../app/queries.ts'

export interface Filters {
  q: string
  collection: string
  type: string
  status: string
}

export const isBusy = (document: Document) =>
  document.latest_version?.status === 'queued' || document.latest_version?.status === 'processing'

const POLL = 2000

export function useDocuments({ q, collection, type, status }: Filters) {
  const deleted = status === 'deleted'
  return useInfiniteQuery({
    queryKey: ['documents', 'list', { q, collection, type, status }],
    queryFn: ({ pageParam }) =>
      body(
        api.GET('/api/v1/documents', {
          params: {
            query: {
              cursor: pageParam,
              q: q || undefined,
              collection_id: collection || undefined,
              type: type || undefined,
              status: deleted || !status ? undefined : (status as Version['status']),
              deleted: deleted || undefined,
            },
          },
        }),
      ),
    ...paged,
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) => page.items.some(isBusy)) ? POLL : false,
  })
}

export function useDocument(id: string) {
  return useQuery({
    queryKey: ['documents', id],
    queryFn: () =>
      body(api.GET('/api/v1/documents/{document_id}', { params: { path: { document_id: id } } })),
    refetchInterval: (query) => (query.state.data && isBusy(query.state.data) ? POLL : false),
  })
}

export const MOST_CHOSEN = 100 // the API accepts no more, and a page holds as many

/** The chosen documents that can still be read. Those deleted or closed since are left out. */
export function useChosen(ids: string[]) {
  return useQuery({
    queryKey: ['documents', 'chosen', ids],
    queryFn: async () => {
      if (ids.length === 0) return []
      const query = { id: ids, limit: MOST_CHOSEN }
      return (await body(api.GET('/api/v1/documents', { params: { query } }))).items
    },
    placeholderData: keepPreviousData,
  })
}

/** After any change. Lists, details, history and the overview all show documents. */
export async function documentsChanged() {
  void queryClient.invalidateQueries({ queryKey: ['admin'] })
  await queryClient.invalidateQueries({ queryKey: ['documents'] })
}
