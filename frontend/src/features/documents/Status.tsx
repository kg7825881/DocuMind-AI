import type { Document } from '../../api/client.ts'

const stages: Record<string, string> = {
  extracting: 'Reading the file',
  chunking: 'Splitting into passages',
  embedding: 'Preparing for search',
}

/** Where a document is in processing. Admins only: others see only finished ones. */
export function Status({ document }: { document: Document }) {
  const latest = document.latest_version
  if (document.deleted_at) return <span className="text-muted">Deleted</span>
  if (!latest) return null
  const isUpdate = document.active_version !== null && latest.version_no !== document.active_version
  switch (latest.status) {
    case 'queued':
      return <span>{isUpdate ? 'Update waiting' : 'Waiting'}</span>
    case 'processing':
      return <span>{stages[latest.stage ?? ''] ?? 'Processing'}…</span>
    case 'failed':
      return (
        <span className="font-semibold text-bad">{isUpdate ? 'Update failed' : 'Failed'}</span>
      )
    default:
      return <span className="text-good">Ready</span>
  }
}
