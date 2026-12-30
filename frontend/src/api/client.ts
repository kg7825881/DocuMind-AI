import createClient from 'openapi-fetch'
import type { components, paths } from './schema.d.ts'
import { authorizedFetch } from './session.ts'

type Schemas = components['schemas']
export type Me = Schemas['Me']
export type Role = Me['role']
export type User = Schemas['UserView']
export type Invite = Schemas['InviteView']
export type OneTimeLink = Schemas['OneTimeLink']
export type Collection = Schemas['CollectionView']
export type Document = Schemas['DocumentView']
export type Version = Schemas['VersionView']
export type Chunk = Schemas['ChunkView']
export type Conversation = Schemas['ConversationView']
export type Message = Schemas['MessageView']
export type Citation = Schemas['CitationView']
export type AuditEvent = Schemas['AuditEventView']
export type Usage = Schemas['UsageView']
export type Service = Schemas['ServiceView']

export const api = createClient<paths>({ baseUrl: location.origin, fetch: authorizedFetch })

/** The body of a call that succeeded. ``authorizedFetch`` has thrown for any other. */
export async function body<T>(call: Promise<{ data?: T }>): Promise<T> {
  return (await call).data as T
}

/** For ``useInfiniteQuery`` with the API's cursors. */
export const paged = {
  initialPageParam: undefined as string | undefined,
  getNextPageParam: (page: { next_cursor: string | null }) => page.next_cursor ?? undefined,
}

/** Follows the cursors to the end, for short lists that a form needs completely. */
export async function every<T>(
  read: (cursor?: string) => Promise<{ items: T[]; next_cursor: string | null }>,
): Promise<T[]> {
  const items: T[] = []
  let cursor: string | undefined
  do {
    const page = await read(cursor)
    items.push(...page.items)
    cursor = page.next_cursor ?? undefined
  } while (cursor)
  return items
}
