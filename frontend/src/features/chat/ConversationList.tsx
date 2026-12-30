import { NavLink } from 'react-router'
import type { Conversation } from '../../api/client.ts'
import { useConversations } from '../../app/queries.ts'
import { groupByAge } from './groupByAge.ts'

const heading = 'px-3 pb-1 text-[0.95rem] text-muted'

export function ConversationList() {
  const query = useConversations()
  const conversations = query.data?.pages.flatMap((page) => page.items) ?? []
  if (conversations.length === 0) return null
  return (
    <nav aria-label="Conversations" className="mt-5 flex min-h-0 flex-col">
      <h2 className={heading}>Your conversations</h2>
      <div className="min-h-0 overflow-y-auto pb-3 max-lg:max-h-80">
        <Links conversations={conversations} />
        <Older query={query} />
      </div>
    </nav>
  )
}

/** The same for members, whose sidebar is mostly this list. */
export function ConversationHistory() {
  const query = useConversations()
  const conversations = query.data?.pages.flatMap((page) => page.items) ?? []
  if (conversations.length === 0) return null
  return (
    <nav aria-label="Conversations" className="mt-5 min-h-0 overflow-y-auto pb-3">
      {groupByAge(conversations).map(([name, group]) => (
        <section key={name} className="mb-4">
          <h2 className={heading}>{name}</h2>
          <Links conversations={group} />
        </section>
      ))}
      <Older query={query} />
    </nav>
  )
}

function Links({ conversations }: { conversations: Conversation[] }) {
  return (
    <ul>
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
    </ul>
  )
}

function Older({ query }: { query: ReturnType<typeof useConversations> }) {
  if (!query.hasNextPage) return null
  return (
    <button
      type="button"
      className="px-3 py-1.5 underline underline-offset-4"
      onClick={() => void query.fetchNextPage()}
    >
      Show older
    </button>
  )
}
