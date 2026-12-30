import { useEffect, useRef, useSyncExternalStore } from 'react'
import type { Citation } from '../../api/client.ts'
import { Button, ButtonLink } from '../../ui/Button.tsx'
import { Dialog } from '../../ui/Dialog.tsx'
import { formatPlace } from '../../ui/format.ts'
import { Marker } from './AnswerText.tsx'
import { sourceAddress } from './sourceAddress.ts'

export function SourceList({
  citations,
  onOpen,
}: {
  citations: Citation[]
  onOpen: (marker: number) => void
}) {
  if (citations.length === 0) return null
  return (
    <div className="mt-5">
      <h3 className="font-semibold">Sources</h3>
      <ul className="mt-1">
        {citations.map((citation) => (
          <li key={citation.marker}>
            <button
              type="button"
              onClick={() => onOpen(citation.marker)}
              className="flex w-full items-baseline gap-2.5 rounded-md py-1 text-left hover:bg-desk"
            >
              <Marker number={citation.marker} />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                <span className="underline decoration-control underline-offset-4">
                  {citation.title}
                </span>
                <span className="text-muted">
                  {formatPlace(citation) && `, ${formatPlace(citation)}`}
                  {!citation.is_current && ' (replaced since)'}
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Source({ citation }: { citation: Citation }) {
  const place = formatPlace(citation)
  return (
    <>
      <p className="[overflow-wrap:anywhere]">
        <strong>{citation.title}</strong>
        {place && <span className="block text-muted">{place}</span>}
      </p>
      {!citation.is_current && (
        <p className="mt-3">
          This document has been replaced since. You see version {citation.version_no}, which the
          answer used.
        </p>
      )}
      <blockquote className="mt-4 whitespace-pre-wrap rounded-md bg-marked p-4 [overflow-wrap:anywhere]">
        {citation.quote}
      </blockquote>
      <ButtonLink to={sourceAddress(citation)} className="mt-4">
        {citation.page_start ? `Open page ${citation.page_start}` : 'Open in the document'}
      </ButtonLink>
    </>
  )
}

const wide = matchMedia('(min-width: 1280px)')

function useIsWide() {
  return useSyncExternalStore(
    (listener) => {
      wide.addEventListener('change', listener)
      return () => wide.removeEventListener('change', listener)
    },
    () => wide.matches,
  )
}

/** Beside the answer if there is room, so both can be read together. Else on top. */
export function SourcePane({ citation, onClose }: { citation: Citation; onClose: () => void }) {
  const isWide = useIsWide()
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    // Return to the marker afterwards, as the dialog does by itself.
    const trigger = document.activeElement
    heading.current?.focus({ preventScroll: true })
    return () => {
      if (trigger instanceof HTMLElement) trigger.focus({ preventScroll: true })
    }
  }, [])
  if (!isWide) {
    return (
      <Dialog title={`Source ${citation.marker}`} onClose={onClose}>
        <Source citation={citation} />
      </Dialog>
    )
  }
  return (
    <aside
      aria-label="Source"
      onKeyDown={(event) => event.key === 'Escape' && onClose()}
      className="sticky top-0 h-dvh overflow-y-auto border-l border-line bg-paper p-6"
    >
      <div className="mb-4 flex items-start justify-between gap-4">
        <h2 ref={heading} tabIndex={-1} className="flex items-center gap-2 text-xl font-bold outline-none">
          Source <Marker number={citation.marker} />
        </h2>
        <Button variant="quiet" className="-my-1" onClick={onClose}>
          Close
        </Button>
      </div>
      <Source citation={citation} />
    </aside>
  )
}
