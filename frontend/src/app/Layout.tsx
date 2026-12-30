import { useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation, useRouteError } from 'react-router'
import { explain } from '../api/errors.ts'
import { resume, useSession } from '../api/session.ts'
import { SignIn } from '../features/account/SignIn.tsx'
import { ConversationList } from '../features/chat/ConversationList.tsx'
import { Button, ButtonLink } from '../ui/Button.tsx'
import { Problem, Waiting } from '../ui/Notice.tsx'
import { Page } from '../ui/Page.tsx'
import { useIsAdmin, useMe } from './queries.ts'

/** Shows the sign-in form in place, so that signing in continues at the same address. */
export function SignedIn() {
  const session = useSession()
  if (session === 'signed-in') return <Outlet />
  if (session === 'signed-out') return <SignIn />
  if (session === 'starting') return <p className="p-8">Loading…</p>
  return (
    <main className="mx-auto max-w-md p-8">
      <Problem>
        <p>DocuMind cannot be reached. Check your connection, or try again in a moment.</p>
        <Button className="mt-3" onClick={() => void resume()}>
          Try again
        </Button>
      </Problem>
    </main>
  )
}

export function AdminOnly() {
  const me = useMe()
  if (!me.data) return <Waiting query={me} what="your account" />
  if (me.data.role === 'admin') return <Outlet />
  return (
    <Page title="Admins only">
      <p>Ask an admin of {me.data.organization.name} if you need something from this page.</p>
    </Page>
  )
}

const everyone = [
  { to: '/', label: 'Ask a question' },
  { to: '/documents', label: 'Documents' },
]
const admins = [
  { to: '/collections', label: 'Collections' },
  { to: '/people', label: 'People' },
  { to: '/overview', label: 'Overview' },
  { to: '/activity', label: 'Activity' },
]

export function Layout() {
  const me = useMe()
  const isAdmin = useIsAdmin()
  const { pathname } = useLocation()
  const [openedAt, setOpenedAt] = useState<string | null>(null)
  const isMenuOpen = openedAt === pathname // going anywhere closes it
  const main = useRef<HTMLElement>(null)
  const previous = useRef(pathname)

  // The browser does this for real page loads: start reading at the new page.
  useEffect(() => {
    const from = previous.current
    previous.current = pathname
    if (from === pathname || (from === '/' && pathname.startsWith('/chat/'))) return
    window.scrollTo(0, 0)
    main.current?.focus({ preventScroll: true })
  }, [pathname])

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[17rem_minmax(0,1fr)]">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-paper focus:p-3"
      >
        Skip to content
      </a>
      <header className="flex flex-col px-3 py-3 lg:sticky lg:top-0 lg:h-dvh lg:py-5">
        <div className="flex items-center justify-between px-3">
          <span className="text-xl font-bold">DocuMind</span>
          <Button
            className="lg:hidden"
            aria-expanded={isMenuOpen}
            aria-controls="menu"
            onClick={() => setOpenedAt(isMenuOpen ? null : pathname)}
          >
            Menu
          </Button>
        </div>
        <div
          id="menu"
          className={`${isMenuOpen ? 'flex' : 'hidden'} min-h-0 grow flex-col pt-4 lg:flex`}
        >
          <nav aria-label="Main">
            <ul>
              {[...everyone, ...(isAdmin ? admins : [])].map(({ to, label }) => (
                <li key={to}>
                  <NavLink
                    to={to}
                    end={to === '/'}
                    className="block rounded-md px-3 py-1.5 hover:bg-paper aria-[current=page]:bg-paper aria-[current=page]:font-bold"
                  >
                    {label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
          <ConversationList />
          <div className="mt-auto border-t border-line pt-3">
            <NavLink
              to="/account"
              className="block rounded-md px-3 py-1.5 hover:bg-paper aria-[current=page]:bg-paper"
            >
              <span className="block font-semibold">{me.data?.display_name ?? 'Your account'}</span>
              <span className="block truncate text-[0.95rem] text-muted">
                {me.data?.organization.name}
              </span>
            </NavLink>
          </div>
        </div>
      </header>
      <main id="main" ref={main} tabIndex={-1} className="min-w-0 outline-none">
        <Outlet />
      </main>
    </div>
  )
}

export function NotFound() {
  return (
    <Page title="Page not found">
      <p className="mb-4">Nothing is at this address, or you do not have access to it.</p>
      <ButtonLink to="/">Ask a question</ButtonLink>
    </Page>
  )
}

/** A defect, or a page that no longer exists because the app was updated meanwhile. */
export function Broken() {
  const error = useRouteError()
  useEffect(() => console.error(error), [error])
  return (
    <main className="mx-auto max-w-md p-8">
      <title>Something went wrong | DocuMind</title>
      <Problem>
        <p>
          {error instanceof Error && error.name === 'ApiError'
            ? explain(error)
            : 'This page could not be shown. DocuMind may have been updated since you opened it.'}
        </p>
        <Button className="mt-3" onClick={() => location.reload()}>
          Reload
        </Button>
      </Problem>
    </main>
  )
}
