import type { ReactNode } from 'react'

/** A titled page. The title also names the browser tab. */
export function Page({
  title,
  actions,
  children,
}: {
  title: string
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="mx-auto w-full max-w-5xl px-4 py-8 sm:px-8">
      <title>{`${title} | DocuMind`}</title>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-3xl font-bold [overflow-wrap:anywhere]">{title}</h1>
        {actions && <div className="flex flex-wrap gap-3">{actions}</div>}
      </div>
      {children}
    </div>
  )
}

export function Section({
  title,
  actions,
  children,
}: {
  title: string
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="mt-10 first:mt-0">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  )
}

/** Scrolls sideways on its own when the screen is narrow, also with the keyboard. */
export function Table({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="region" aria-label={label} tabIndex={0} className="overflow-x-auto rounded-lg bg-paper">
      <table className="w-full border-collapse text-left [&_td]:px-4 [&_td]:py-2.5 [&_td]:align-top [&_th]:px-4 [&_th]:py-2.5 [&_th]:align-top [&_thead_th]:border-b [&_thead_th]:border-control [&_tbody_tr+tr]:border-t [&_tbody_tr+tr]:border-line [&_td_button]:-my-1.5">
        {children}
      </table>
    </div>
  )
}

export function MoreButton({
  query,
}: {
  query: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => unknown }
}) {
  if (!query.hasNextPage) return null
  return (
    <button
      type="button"
      disabled={query.isFetchingNextPage}
      onClick={() => void query.fetchNextPage()}
      className="mt-4 min-h-10 rounded-md border border-control bg-paper px-4 font-semibold hover:bg-desk"
    >
      {query.isFetchingNextPage ? 'Loading…' : 'Show more'}
    </button>
  )
}
