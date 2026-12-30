import { type RefObject, useEffect, useRef } from 'react'
import { useLocation } from 'react-router'

/** The browser does this for real page loads: start reading at the new page. */
export function useStartOfPage(main: RefObject<HTMLElement | null>) {
  const { pathname } = useLocation()
  const previous = useRef(pathname)
  useEffect(() => {
    const from = previous.current
    previous.current = pathname
    if (from === pathname || (from === '/' && pathname.startsWith('/chat/'))) return
    window.scrollTo(0, 0)
    // Unless the page has put the focus somewhere itself, such as where questions are written.
    const focused = document.activeElement
    if (focused === main.current || !main.current?.contains(focused)) {
      main.current?.focus({ preventScroll: true })
    }
  }, [pathname, main])
}
