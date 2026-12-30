import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import type { Citation } from '../../api/client.ts'
import { AnswerText } from './AnswerText.tsx'
import { sourceAddress } from './sourceAddress.ts'

const citation: Citation = {
  marker: 1,
  document_id: 'd1',
  title: 'Handbook',
  version_no: 2,
  is_current: true,
  quote: 'Refunds take 30 days.',
  page_start: null,
  page_end: null,
  row_start: null,
  row_end: null,
  line_start: null,
  line_end: null,
  heading_path: [],
}

test('a marker opens its source', async () => {
  const onOpen = vi.fn()
  render(<AnswerText text="**30 days** [S1]." citations={[citation]} onOpen={onOpen} />)
  await userEvent.click(screen.getByRole('button', { name: 'Source 1: Handbook' }))
  expect(onOpen).toHaveBeenCalledWith(1)
})

test('markers without a source, or in code, are not buttons', () => {
  render(<AnswerText text={'A [S7]. `x[S1]`'} citations={[citation]} onOpen={vi.fn()} />)
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText('x[S1]')).toBeInTheDocument()
})

test('an answer that repeats a hostile document can load and link nothing', () => {
  const text = [
    '![x](https://evil.example/?q=secret)',
    '<img src="https://evil.example" onerror="alert(1)"><script>alert(1)</script>',
    '[Sign in](https://evil.example) <a href="javascript:alert(1)">here</a>',
    'https://evil.example',
    '<cite marker="1">fake</cite>',
  ].join('\n\n')
  const { container } = render(<AnswerText text={text} citations={[citation]} onOpen={vi.fn()} />)
  expect(container.querySelector('img, script, a, iframe, button, [src], [href]')).toBeNull()
  expect(container).toHaveTextContent('Sign in (https://evil.example)')
})

test('the address of a source leads to the version and place that were cited', () => {
  const at = (place: Partial<Citation>) => sourceAddress({ ...citation, ...place })
  expect(at({ page_start: 3, page_end: 4 })).toBe('/documents/d1/file?version=2&page=3')
  expect(at({ row_start: 2, row_end: 9 })).toBe('/documents/d1/file?version=2&rows=2-9')
  expect(at({ line_start: 5 })).toBe('/documents/d1/file?version=2&lines=5-5')
})

test('a marker keeps the focus while the rest of the answer arrives', () => {
  const show = (text: string) => (
    <AnswerText text={text} citations={[citation]} onOpen={vi.fn()} />
  )
  const { rerender } = render(show('30 days [S1]'))
  const marker = screen.getByRole('button')
  marker.focus()
  rerender(show('30 days [S1], and'))
  expect(marker).toHaveFocus()
})
