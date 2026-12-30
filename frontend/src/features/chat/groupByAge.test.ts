import { expect, test } from 'vitest'
import { groupByAge } from './groupByAge.ts'

test('groups by calendar day, not by hours passed', () => {
  const now = new Date(2026, 11, 30, 0, 30)
  const at = (day: number, hour: number) => ({
    created_at: new Date(2026, 11, day, hour).toISOString(),
  })
  const [today, yesterday, weekAgo, older] = [at(30, 0), at(29, 23), at(23, 0), at(22, 23)]
  expect(groupByAge([today, yesterday, weekAgo, older], now)).toEqual([
    ['Today', [today]],
    ['Previous 7 days', [yesterday, weekAgo]],
    ['Older', [older]],
  ])
  expect(groupByAge([older], now)).toEqual([['Older', [older]]])
})
