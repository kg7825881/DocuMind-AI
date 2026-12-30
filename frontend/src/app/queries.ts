import { QueryCache, QueryClient, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, body, every, paged } from '../api/client.ts'
import { ApiError, hasCode } from '../api/errors.ts'

export const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({
    // The person's role has changed since it was read, so the menu is out of date.
    onError: (error) => {
      if (hasCode(error, 'forbidden')) void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
  }),
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      // A refusal stays a refusal. Only failures are worth repeating.
      retry: (failures, error) =>
        failures < 2 && !(error instanceof ApiError && error.status < 500),
    },
  },
})

export function useMe() {
  return useQuery({ queryKey: ['me'], queryFn: () => body(api.GET('/api/v1/me')) })
}

export function useIsAdmin(): boolean {
  return useMe().data?.role === 'admin'
}

/** All readable collections. There are few, and every filter needs the whole list. */
export function useCollections() {
  return useQuery({
    queryKey: ['collections'],
    queryFn: async () => {
      const all = await every((cursor) =>
        body(api.GET('/api/v1/collections', { params: { query: { limit: 100, cursor } } })),
      )
      return all.sort((a, b) => a.name.localeCompare(b.name))
    },
  })
}

export function useConversations() {
  return useInfiniteQuery({
    queryKey: ['conversations'],
    queryFn: ({ pageParam }) =>
      body(
        api.GET('/api/v1/conversations', { params: { query: { limit: 30, cursor: pageParam } } }),
      ),
    ...paged,
  })
}

export function usePeople(search: string) {
  return useInfiniteQuery({
    queryKey: ['people', search],
    queryFn: ({ pageParam }) =>
      body(
        api.GET('/api/v1/users', {
          params: { query: { limit: 50, cursor: pageParam, q: search || undefined } },
        }),
      ),
    placeholderData: (previous) => previous,
    ...paged,
  })
}
