import { useState } from 'react'
import type { Usage } from '../../api/client.ts'
import { count, formatNumber } from '../../ui/format.ts'
import { Table } from '../../ui/Page.tsx'

// The server counts in days of UTC, so the dates must not shift to the local time zone.
const dayName = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', timeZone: 'UTC' })
const nameOf = (date: string) => dayName.format(new Date(`${date}T00:00:00Z`))

/** The next round number, so that the axis reads easily. */
function roundUp(value: number): number {
  const power = 10 ** Math.floor(Math.log10(Math.max(value, 1)))
  return [1, 2, 4, 5, 10].map((step) => step * power).find((limit) => limit >= value) ?? value
}

/** Questions per day. The table below it holds the same numbers for everyone. */
export function DailyChart({ days }: { days: Usage['days'] }) {
  const [hovered, setHovered] = useState<number | null>(null)
  const top = roundUp(Math.max(...days.map((day) => day.totals.questions)))
  const shown = hovered === null ? null : days[hovered]
  const middle = days[Math.floor((days.length - 1) / 2)]
  return (
    <figure className="rounded-lg bg-paper p-5">
      <figcaption className="flex flex-wrap justify-between gap-x-6">
        <span className="font-bold">Questions per day</span>
        <span className="text-muted">
          {shown
            ? `${nameOf(shown.date)}: ${count(shown.totals.questions, 'question')}, ${formatNumber(shown.totals.declined)} not found, ${formatNumber(shown.totals.failed)} failed`
            : 'Days are in UTC'}
        </span>
      </figcaption>
      <div aria-hidden="true" className="mt-4 grid grid-cols-[auto_1fr] gap-x-2">
        <div className="flex h-40 flex-col justify-between text-right text-[0.9rem] leading-none text-muted">
          <span>{formatNumber(top)}</span>
          <span>0</span>
        </div>
        <div
          className="flex h-40 items-end border-t border-b border-line"
          onPointerLeave={() => setHovered(null)}
        >
          {days.map((day, index) => (
            <div
              key={day.date}
              onPointerEnter={() => setHovered(index)}
              className={`flex h-full min-w-0 grow basis-0 items-end justify-center px-px ${hovered === index ? 'bg-desk' : ''}`}
            >
              <div
                className="w-full max-w-6 rounded-t bg-bar"
                style={{ height: `${(100 * day.totals.questions) / top}%` }}
              />
            </div>
          ))}
        </div>
        <span />
        <div className="mt-1 flex justify-between text-[0.9rem] text-muted">
          {[days[0], middle, days.at(-1)].map(
            (day) => day && <span key={day.date}>{nameOf(day.date)}</span>,
          )}
        </div>
      </div>
      <details className="mt-3">
        <summary className="w-fit">Show as a table</summary>
        <Table label="Questions per day">
          <thead>
            <tr>
              <th scope="col">Day</th>
              <th scope="col">Questions</th>
              <th scope="col">Not found</th>
              <th scope="col">Failed</th>
            </tr>
          </thead>
          <tbody>
            {days
              .filter((day) => day.totals.questions > 0)
              .map(({ date, totals }) => (
                <tr key={date}>
                  <th scope="row" className="font-normal">
                    {nameOf(date)}
                  </th>
                  <td>{formatNumber(totals.questions)}</td>
                  <td>{formatNumber(totals.declined)}</td>
                  <td>{formatNumber(totals.failed)}</td>
                </tr>
              ))}
          </tbody>
        </Table>
      </details>
    </figure>
  )
}
