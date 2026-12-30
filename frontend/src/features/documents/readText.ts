/** Decodes a text file as the server did, so that line numbers mean the same. */
export function decode(data: ArrayBuffer): string {
  const [first, second] = new Uint8Array(data, 0, Math.min(2, data.byteLength))
  let text: string
  if (first === 0xff && second === 0xfe) text = new TextDecoder('utf-16le').decode(data)
  else if (first === 0xfe && second === 0xff) text = new TextDecoder('utf-16be').decode(data)
  else {
    try {
      text = new TextDecoder('utf-8', { fatal: true }).decode(data)
    } catch {
      text = new TextDecoder('windows-1252').decode(data)
    }
  }
  return text.replace(/\r\n?|\f/g, '\n')
}

/** Rows of a CSV file. Quoted cells may contain separators, quotes and line breaks. */
export function parseTable(text: string): string[][] {
  return parseWith(text, separatorOf(text))
}

/** The separator that gives the first rows the most consistent width. */
function separatorOf(text: string): string {
  const sample = text.slice(0, 50_000)
  let best = { separator: ',', matching: 0, width: 0 }
  for (const separator of [',', ';', '\t', '|']) {
    const widths = parseWith(sample, separator)
      .slice(0, 20)
      .map((row) => row.length)
    const width = Math.min(...widths)
    const matching = width > 1 ? widths.filter((other) => other === width).length : 0
    if (matching > best.matching || (matching === best.matching && width > best.width)) {
      best = { separator, matching, width }
    }
  }
  return best.separator
}

function parseWith(text: string, separator: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let isQuoted = false
  for (let index = 0; index < text.length; index++) {
    const character = text[index]
    if (isQuoted) {
      if (character !== '"') cell += character
      else if (text[index + 1] === '"') cell += text[++index]
      else isQuoted = false
    } else if (character === '"' && cell === '') isQuoted = true
    else if (character === separator) {
      row.push(cell)
      cell = ''
    } else if (character === '\n') {
      rows.push([...row, cell])
      row = []
      cell = ''
    } else cell += character
  }
  if (cell !== '' || row.length > 0) rows.push([...row, cell])
  return rows
}

export interface Range {
  start: number
  end: number
}

/** Reads "3-8" from an address. */
export function parseRange(value: string | null): Range | null {
  const match = /^(\d{1,9})(?:-(\d{1,9}))?$/.exec(value ?? '')
  if (!match) return null
  const start = Number(match[1])
  return { start, end: Math.max(start, Number(match[2] ?? start)) }
}

/** The part of a long file to show: around the cited place, or the beginning. */
export function windowOf(total: number, focus: Range | null, size: number): Range {
  const start = Math.max(1, Math.min((focus?.start ?? 1) - Math.floor(size / 4), total - size + 1))
  return { start, end: Math.min(total, start + size - 1) }
}
