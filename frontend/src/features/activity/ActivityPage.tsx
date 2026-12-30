import { useInfiniteQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { api, type AuditEvent, body, paged } from '../../api/client.ts'
import { count, formatTime } from '../../ui/format.ts'
import { Waiting } from '../../ui/Notice.tsx'
import { MoreButton, Page, Table } from '../../ui/Page.tsx'

const actions: Record<string, string> = {
  'collection.created': 'Created a collection',
  'collection.deleted': 'Deleted a collection',
  'collection.updated': 'Changed a collection',
  'collection.grants_changed': 'Changed who can read a collection',
  'document.deleted': 'Deleted a document',
  'document.replaced': 'Uploaded a new version',
  'document.restored': 'Restored a deleted document',
  'document.updated': 'Changed a document',
  'document.uploaded': 'Uploaded a document',
  'document.version_restored': 'Went back to an earlier version',
  'document.version_retried': 'Processed a version again',
  'document.grants_changed': 'Changed who can read a document',
  'invite.join_created': 'Created an invite',
  'invite.reset_created': 'Created a password reset link',
  'invite.join_accepted': 'Joined with an invite',
  'invite.reset_accepted': 'Set a new password with a link',
  'invite.cancelled': 'Cancelled an invite',
  'session.started': 'Signed in',
  'session.all_ended': 'Signed out everywhere',
  'session.token_reuse_detected': 'Session ended: an old sign-in cookie was used again',
  'user.password_changed': 'Changed their password',
  'user.updated': 'Changed a person',
}

/** The details worth reading. The rest are IDs. */
function describe({ details }: AuditEvent): string {
  const parts: string[] = []
  const { role, is_active, added, removed } = details as Record<string, unknown>
  if (role) parts.push(role === 'admin' ? 'now an admin' : 'now a member')
  if (typeof is_active === 'boolean') parts.push(is_active ? 'reactivated' : 'deactivated')
  if (Array.isArray(added) && added.length) {
    parts.push(`${count(added.length, 'person', 'people')} added`)
  }
  if (Array.isArray(removed) && removed.length) {
    parts.push(`${count(removed.length, 'person', 'people')} removed`)
  }
  return parts.join(', ')
}

export function ActivityPage() {
  const query = useInfiniteQuery({
    queryKey: ['admin', 'audit'],
    queryFn: ({ pageParam }) =>
      body(api.GET('/api/v1/admin/audit', { params: { query: { cursor: pageParam } } })),
    ...paged,
  })
  const events = query.data?.pages.flatMap((page) => page.items) ?? []
  return (
    <Page title="Activity">
      <p className="mb-6 max-w-prose">
        Who changed what, and who signed in. Kept for a year. Questions and answers are private and
        never appear here.
      </p>
      {!query.data && <Waiting query={query} what="activity" />}
      {query.data && (
        <Table label="Activity">
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">Who</th>
              <th scope="col">What</th>
              <th scope="col">From address</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event) => (
              <tr key={event.id}>
                <td className="whitespace-nowrap">{formatTime(event.created_at)}</td>
                <td>{event.actor_name ?? 'Operator'}</td>
                <td className="min-w-60 [overflow-wrap:anywhere]">
                  {actions[event.action] ?? event.action}
                  {event.target_name && (
                    <>
                      :{' '}
                      {event.target_type === 'document' ? (
                        <Link
                          to={`/documents/${event.target_id}`}
                          className="underline underline-offset-4"
                        >
                          {event.target_name}
                        </Link>
                      ) : (
                        event.target_name
                      )}
                    </>
                  )}
                  {describe(event) && <span className="block text-muted">{describe(event)}</span>}
                </td>
                <td>{event.ip}</td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <MoreButton query={query} />
    </Page>
  )
}
