import { createContext, useContext } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import type { Citation } from '../../api/client.ts'
import { citationMarkers } from './markers.ts'

export function Marker({ number }: { number: number }) {
  return (
    <span className="inline-block min-w-5 rounded-sm bg-marker px-1 text-center text-[0.85em] font-bold leading-snug text-on-marker">
      {number}
    </span>
  )
}

const Sources = createContext<{ citations: Citation[]; onOpen: (marker: number) => void }>({
  citations: [],
  onOpen: () => undefined,
})

function MarkerButton({ marker }: { marker: number }) {
  const { citations, onOpen } = useContext(Sources)
  const source = citations.find((citation) => citation.marker === marker)
  if (!source) return null
  return (
    <button
      type="button"
      onClick={() => onOpen(marker)}
      aria-label={`Source ${marker}: ${source.title}`}
      className="mx-0.5 align-baseline not-italic"
    >
      <Marker number={marker} />
    </button>
  )
}

// Outside the component: new functions would make React replace every marker each time
// something changes, and a replaced button loses the keyboard focus.
const components: Components = {
  a: ({ children, href }) => (
    <span>
      {children}
      {href && String(children) !== href && ` (${href})`}
    </span>
  ),
  cite: ({ node }) => <MarkerButton marker={Number(node?.properties.marker)} />,
}

/**
 * An answer, as Markdown. The text may repeat what a hostile document says, so it cannot
 * load anything or link anywhere: no HTML, no images, and addresses are only text.
 */
export function AnswerText({
  text,
  citations,
  onOpen,
}: {
  text: string
  citations: Citation[]
  onOpen: (marker: number) => void
}) {
  return (
    <Sources value={{ citations, onOpen }}>
      <div className="prose">
        <Markdown
          remarkPlugins={[remarkGfm, citationMarkers]}
          components={components}
          disallowedElements={['img', 'input']}
          skipHtml
        >
          {text}
        </Markdown>
      </div>
    </Sources>
  )
}
