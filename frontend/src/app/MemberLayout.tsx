import { type ReactNode, useId, useRef, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router'
import type { Me } from '../api/client.ts'
import { explain } from '../api/errors.ts'
import { signOut } from '../api/session.ts'
import { ConversationHistory } from '../features/chat/ConversationList.tsx'
import { Button } from '../ui/Button.tsx'
import { Problem } from '../ui/Notice.tsx'
import { SkipLink } from '../ui/SkipLink.tsx'
import { useStartOfPage } from './useStartOfPage.ts'

const item =
  'flex min-h-10 w-full items-center gap-3 rounded-md px-3 py-1.5 text-left hover:bg-paper ' +
  'aria-[current=page]:font-semibold'

/** For everyone who is not an admin: a chat, their earlier chats, and their profile. */
export function MemberLayout({ me }: { me: Me }) {
  const location = useLocation()
  const [openedAt, setOpenedAt] = useState<string | null>(null)
  const isMenuOpen = openedAt === location.key // going anywhere closes it
  const main = useRef<HTMLElement>(null)
  useStartOfPage(main)

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[17rem_minmax(0,1fr)]">
      <SkipLink />
      <header
        className={`sticky top-0 z-10 flex flex-col bg-desk px-3 py-3 lg:h-dvh lg:py-5 ${isMenuOpen ? 'h-dvh' : ''}`}
      >
        <div className="flex items-center justify-between px-3">
          <span className="text-xl font-bold">DocuMind</span>
          <Button
            className="lg:hidden"
            aria-expanded={isMenuOpen}
            aria-controls="menu"
            onClick={() => setOpenedAt(isMenuOpen ? null : location.key)}
          >
            Menu
          </Button>
        </div>
        <div
          id="menu"
          className={`${isMenuOpen ? 'flex' : 'hidden'} min-h-0 grow flex-col pt-4 lg:flex`}
        >
          <nav aria-label="Main">
            <ul className="space-y-1">
              <li>
                <NavLink to="/" end className={`${item} border border-control bg-paper`}>
                  <Icon>
                    <path d="M12 5v14M5 12h14" />
                  </Icon>
                  New chat
                </NavLink>
              </li>
              <li>
                <NavLink to="/documents" className={`${item} aria-[current=page]:bg-paper`}>
                  <Icon>
                    <path d="M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6" />
                  </Icon>
                  Documents
                </NavLink>
              </li>
            </ul>
          </nav>
          <ConversationHistory />
          <Profile me={me} />
        </div>
      </header>
      <main
        id="main"
        ref={main}
        tabIndex={-1}
        className="min-w-0 bg-paper outline-none"
      >
        <Outlet />
      </main>
    </div>
  )
}

/** The browser closes the menu on Escape and on a click elsewhere. */
function Profile({ me }: { me: Me }) {
  const id = useId()
  const menu = useRef<HTMLDivElement>(null)
  const [error, setError] = useState<unknown>(null)
  const initials = me.display_name
    .split(/\s+/)
    .map((word) => [...word][0] ?? '')
    .filter((_, index, all) => index === 0 || index === all.length - 1)
    .join('')
    .toUpperCase()
  return (
    <div className="mt-auto border-t border-line pt-3">
      <button type="button" popoverTarget={id} className={item}>
        <span
          aria-hidden
          className="grid size-9 shrink-0 place-items-center rounded-full bg-action text-[0.95rem] font-semibold text-on-action"
        >
          {initials}
        </span>
        <span className="min-w-0">
          <span className="block truncate font-semibold">{me.display_name}</span>
          <span className="block truncate text-[0.95rem] text-muted">{me.organization.name}</span>
        </span>
      </button>
      <div
        id={id}
        ref={menu}
        popover="auto"
        className="fixed inset-auto bottom-21 left-3 w-64 rounded-lg border border-control bg-paper p-2 text-ink shadow-lg"
      >
        <p className="truncate px-3 py-1.5 text-[0.95rem] text-muted">{me.email}</p>
        <Link
          to="/account"
          className={`${item} hover:bg-desk`}
          onClick={() => menu.current?.hidePopover()}
        >
          Your account
        </Link>
        <button
          type="button"
          className={`${item} hover:bg-desk`}
          onClick={() => signOut().catch(setError)}
        >
          Sign out
        </button>
        {error !== null && <Problem className="mt-2">{explain(error)}</Problem>}
      </div>
    </div>
  )
}

function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      aria-hidden
      viewBox="0 0 24 24"
      className="size-5 shrink-0 fill-none stroke-current stroke-2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {children}
    </svg>
  )
}
