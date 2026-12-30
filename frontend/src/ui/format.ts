const dates = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const times = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const numbers = new Intl.NumberFormat()

export const formatDate = (value: string) => dates.format(new Date(value))
export const formatTime = (value: string) => times.format(new Date(value))
export const formatNumber = (value: number) => numbers.format(value)

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export function formatDuration(milliseconds: number): string {
  if (milliseconds < 1000) return `${Math.round(milliseconds)} ms`
  return `${(milliseconds / 1000).toFixed(1)} s`
}

export function count(amount: number, one: string, many = `${one}s`): string {
  return `${formatNumber(amount)} ${amount === 1 ? one : many}`
}

const types: Record<string, string> = {
  'application/pdf': 'PDF',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'Word',
  'text/csv': 'CSV',
  'text/markdown': 'Markdown',
  'text/plain': 'Text',
}
export const mediaTypes = Object.entries(types)
export const formatType = (mediaType: string | null) => (mediaType && types[mediaType]) || 'File'

interface Place {
  heading_path: string[]
  page_start: number | null
  page_end: number | null
  row_start: number | null
  row_end: number | null
  line_start: number | null
  line_end: number | null
}

/** Where a passage is, as someone would look it up: "Refunds, page 3". */
export function formatPlace(place: Place): string {
  const range = (unit: string, start: number | null, end: number | null) => {
    if (start === null) return null
    return end === null || end === start ? `${unit} ${start}` : `${unit}s ${start} to ${end}`
  }
  const position =
    range('page', place.page_start, place.page_end) ??
    range('row', place.row_start, place.row_end) ??
    range('line', place.line_start, place.line_end)
  const parts = [place.heading_path.join(' › '), position].filter(Boolean).join(', ')
  return parts.charAt(0).toUpperCase() + parts.slice(1)
}
