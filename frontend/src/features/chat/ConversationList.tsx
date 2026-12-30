import { NavLink } from 'react-router'
import { useConversations } from '../../app/queries.ts'

export function ConversationList() {
  const query = useConversations()
  const conversations = query.data?.pages.flatMap((page) => page.items) ?? []
  if (conversations.length === 0) return null
  return (
    <nav aria-label="Conversations" className="mt-5 flex min-h-0 flex-col">
      <h2 className="px-3 pb-1 text-[0.95rem] text-muted">Your conversations</h2>
      <ul className="min-h-0 overflow-y-auto pb-3 max-lg:max-h-80">
        {conversations.map(({ id, title }) => (
          <li key={id}>
            <NavLink
              to={`/chat/${id}`}
              className="block truncate rounded-md px-3 py-1.5 hover:bg-paper aria-[current=page]:bg-paper aria-[current=page]:font-semibold"
            >
              {title || 'Conversation'}
            </NavLink>
          </li>
        ))}
        {query.hasNextPage && (
          <li>
            <button
              type="button"
              className="px-3 py-1.5 underline underline-offset-4"
              onClick={() => void query.fetchNextPage()}
            >
              Show older
            </button>
          </li>
        )}
      </ul>
    </nav>
  )
}
