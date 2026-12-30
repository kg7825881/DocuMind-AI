import type { ReactNode } from 'react'
import { explain } from '../api/errors.ts'
import { Button } from './Button.tsx'

/** Something went wrong. Read out by screen readers as soon as it appears. */
export function Problem({ children, className = '' }: { children: ReactNode; className?: string }) {
  return (
    <div role="alert" className={`rounded-md bg-bad-soft px-4 py-3 text-ink ${className}`}>
      {children}
    </div>
  )
}

interface QueryLike {
  isPending: boolean
  isError: boolean
  error: unknown
  refetch: () => unknown
}

/** What to show while a list or page has no data yet. Null once it has. */
export function Waiting({ query, what }: { query: QueryLike; what: string }) {
  if (query.isPending) {
    return (
      <p role="status" className="py-6 text-muted">
        Loading {what}…
      </p>
    )
  }
  if (query.isError) {
    return (
      <Problem className="my-4">
        <p>{explain(query.error)}</p>
        <Button className="mt-3" onClick={() => void query.refetch()}>
          Try again
        </Button>
      </Problem>
    )
  }
  return null
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed border-control px-6 py-10 text-center">
      <p className="text-lg font-semibold">{title}</p>
      {children && <div className="mx-auto mt-1 max-w-prose text-muted">{children}</div>}
    </div>
  )
}
