import type { Citation } from '../../api/client.ts'

/** The address that opens the cited version at the cited place. */
export function sourceAddress(citation: Citation): string {
  const query = new URLSearchParams({ version: String(citation.version_no) })
  if (citation.page_start) query.set('page', String(citation.page_start))
  else if (citation.row_start) query.set('rows', range(citation.row_start, citation.row_end))
  else if (citation.line_start) query.set('lines', range(citation.line_start, citation.line_end))
  return `/documents/${citation.document_id}/file?${query}`
}

const range = (start: number, end: number | null) => `${start}-${end ?? start}`
