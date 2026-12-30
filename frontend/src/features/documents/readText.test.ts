import { expect, test } from 'vitest'
import { decode, parseRange, parseTable, windowOf } from './readText.ts'

const bytes = (...values: number[]) => new Uint8Array(values).buffer

test('text is decoded like on the server, so line numbers match', () => {
  expect(decode(new TextEncoder().encode('é\r\nb\rc\fd').buffer)).toBe('é\nb\nc\nd')
  expect(decode(bytes(0xef, 0xbb, 0xbf, 0x61))).toBe('a')
  expect(decode(bytes(0xff, 0xfe, 0x61, 0x00))).toBe('a')
  expect(decode(bytes(0xfe, 0xff, 0x00, 0x61))).toBe('a')
  expect(decode(bytes(0x63, 0x61, 0x66, 0xe9))).toBe('café')
  expect(decode(bytes())).toBe('')
})

test('tables keep quoted separators, quotes and line breaks', () => {
  expect(parseTable('a,b\n"1,5","say ""hi""\nthere"\n')).toEqual([
    ['a', 'b'],
    ['1,5', 'say "hi"\nthere'],
  ])
})

test.each([';', '\t', '|'])('the separator %j is recognised', (separator) => {
  const text = `Name${separator}Price\nLamp${separator}1,50\nSofa${separator}900\n`
  expect(parseTable(text)[1]).toEqual(['Lamp', '1,50'])
})

test('a single column stays one', () => {
  expect(parseTable('Name\nLamp')).toEqual([['Name'], ['Lamp']])
})

test('ranges come from the address, so anything may be in them', () => {
  expect(parseRange('3-8')).toEqual({ start: 3, end: 8 })
  expect(parseRange('3')).toEqual({ start: 3, end: 3 })
  expect(parseRange('8-3')).toEqual({ start: 8, end: 8 })
  for (const bad of [null, '', 'x', '-1', '1-', '1e9', '99999999999']) {
    expect(parseRange(bad)).toBeNull()
  }
})

test('a long file is cut around the cited place', () => {
  expect(windowOf(10, null, 100)).toEqual({ start: 1, end: 10 })
  expect(windowOf(1000, { start: 500, end: 501 }, 100)).toEqual({ start: 475, end: 574 })
  expect(windowOf(1000, { start: 999, end: 999 }, 100)).toEqual({ start: 901, end: 1000 })
})
