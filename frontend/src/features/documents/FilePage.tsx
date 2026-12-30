import { useQuery } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef } from 'react'
import { useParams, useSearchParams } from 'react-router'
import { authorizedFetch } from '../../api/session.ts'
import { Button, ButtonLink } from '../../ui/Button.tsx'
import { formatNumber } from '../../ui/format.ts'
import { Empty, Waiting } from '../../ui/Notice.tsx'
import { Table } from '../../ui/Page.tsx'
import { useDocument } from './queries.ts'
import { decode, parseRange, parseTable, type Range, windowOf } from './readText.ts'

const LINES = 1500
const ROWS = 400

interface StoredFile {
  data: ArrayBuffer
  type: string
  name: string
}

async function readFile(id: string, version: string | null, signal: AbortSignal) {
  const query = version ? `?version=${encodeURIComponent(version)}` : ''
  const response = await authorizedFetch(
    new Request(`/api/v1/documents/${id}/content${query}`, { signal }),
  )
  const name = /filename\*=UTF-8''(\S+)/.exec(response.headers.get('Content-Disposition') ?? '')
  return {
    data: await response.arrayBuffer(),
    type: response.headers.get('Content-Type')?.split(';')[0] ?? '',
    name: decodeURIComponent(name?.[1] ?? 'document'),
  }
}

/** The original file, at the place an answer cites. */
export function FilePage() {
  const { documentId = '' } = useParams()
  const [params] = useSearchParams()
  const version = params.get('version')
  const details = useDocument(documentId)
  const file = useQuery({
    queryKey: ['file', documentId, version],
    queryFn: ({ signal }) => readFile(documentId, version, signal),
    gcTime: 0, // files can be large, and access can end
    staleTime: Number.POSITIVE_INFINITY,
  })
  const title = details.data?.title ?? 'Document'
  const isOld = version !== null && details.data && Number(version) !== details.data.active_version
  return (
    <div className="flex h-dvh flex-col px-4 py-5 sm:px-6">
      <title>{`${title} | DocuMind`}</title>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold [overflow-wrap:anywhere]">{title}</h1>
          {isOld && <p>This is version {version}, which has been replaced since.</p>}
        </div>
        <div className="flex flex-wrap gap-3">
          <ButtonLink to={`/documents/${documentId}`}>About this document</ButtonLink>
          {file.data && <Button onClick={() => save(file.data)}>Download</Button>}
        </div>
      </div>
      {file.data ? <Content file={file.data} /> : <Waiting query={file} what="the file" />}
    </div>
  )
}

function save({ data, name }: StoredFile) {
  // No type that a browser would open: an uploaded page must never run on our address.
  const address = URL.createObjectURL(new Blob([data], { type: 'application/octet-stream' }))
  const link = document.createElement('a')
  link.href = address
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(address), 60_000)
}

function Content({ file }: { file: StoredFile }) {
  const [params] = useSearchParams()
  switch (file.type) {
    case 'application/pdf':
      return <Pdf data={file.data} page={parseRange(params.get('page'))?.start ?? 1} />
    case 'text/csv':
      return <Rows text={decode(file.data)} marked={parseRange(params.get('rows'))} />
    case 'text/plain':
    case 'text/markdown':
      return <Lines text={decode(file.data)} marked={parseRange(params.get('lines'))} />
    default:
      return (
        <Empty title="This file cannot be shown here">
          <p>Download it to open it in Word or another program.</p>
        </Empty>
      )
  }
}

/** Uses the browser's own viewer, which runs apart from this page. */
function Pdf({ data, page }: { data: ArrayBuffer; page: number }) {
  const frame = useRef<HTMLIFrameElement>(null)
  useEffect(() => {
    const address = URL.createObjectURL(new Blob([data], { type: 'application/pdf' }))
    if (frame.current) frame.current.src = `${address}#page=${page}`
    return () => URL.revokeObjectURL(address)
  }, [data, page])
  if (!navigator.pdfViewerEnabled) {
    return (
      <Empty title="This browser cannot show PDF files">
        <p>Download the file and go to page {page}.</p>
      </Empty>
    )
  }
  return (
    <iframe ref={frame} title="PDF" className="min-h-0 grow rounded-lg bg-paper" />
  )
}

function Part({ shown, total, unit }: { shown: Range; total: number; unit: string }) {
  if (shown.start === 1 && shown.end === total) return null
  return (
    <p className="mb-2 text-muted">
      Showing {unit} {formatNumber(shown.start)} to {formatNumber(shown.end)} of{' '}
      {formatNumber(total)}. Download the file to see the rest.
    </p>
  )
}

/** Brings the marked part into view once it is there. */
function useReveal<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  useEffect(() => ref.current?.scrollIntoView({ block: 'center' }), [])
  return ref
}

function Lines({ text, marked }: { text: string; marked: Range | null }) {
  const target = useReveal<HTMLElement>()
  const lines = text.split('\n')
  const shown = windowOf(lines.length, marked, LINES)
  const from = (start: number, end: number): ReactNode =>
    end >= start ? `${lines.slice(start - 1, end).join('\n')}\n` : null
  // A line from an old address may be past the end.
  const start = marked && Math.min(marked.start, shown.end + 1)
  const end = marked && Math.min(marked.end, shown.end)
  return (
    <>
      <Part shown={shown} total={lines.length} unit="lines" />
      <div
        role="region"
        aria-label="File content"
        tabIndex={0}
        className="min-h-0 grow overflow-y-auto rounded-lg bg-paper p-6"
      >
        <pre className="max-w-[80ch] whitespace-pre-wrap font-sans [overflow-wrap:anywhere]">
          {start && end ? (
            <>
              {from(shown.start, start - 1)}
              <mark ref={target} className="bg-marked text-ink">
                {from(start, end)}
              </mark>
              {from(end + 1, shown.end)}
            </>
          ) : (
            from(shown.start, shown.end)
          )}
        </pre>
      </div>
    </>
  )
}

function Rows({ text, marked }: { text: string; marked: Range | null }) {
  const target = useReveal<HTMLTableRowElement>()
  const [header = [], ...rows] = parseTable(text)
  // Row 1 holds the column names, as in a spreadsheet, so the first of these is row 2.
  const total = rows.length + 1
  const shown = windowOf(total, marked, ROWS)
  const first = Math.max(2, shown.start)
  return (
    <>
      <Part shown={shown} total={total} unit="rows" />
      <div className="min-h-0 grow overflow-y-auto">
        <Table label="File content">
          <thead>
            <tr>
              <th scope="col">Row</th>
              {header.map((name, index) => (
                <th key={index} scope="col">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(first - 2, shown.end - 1).map((cells, index) => {
              const number = first + index
              const isMarked = marked && number >= marked.start && number <= marked.end
              return (
                <tr
                  key={number}
                  ref={number === marked?.start ? target : undefined}
                  className={isMarked ? 'bg-marked' : ''}
                >
                  <th scope="row" className="font-normal text-muted">
                    {number}
                  </th>
                  {cells.map((cell, column) => (
                    <td key={column}>{cell}</td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </Table>
      </div>
    </>
  )
}
