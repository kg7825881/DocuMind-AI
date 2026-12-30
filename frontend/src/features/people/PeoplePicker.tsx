import { useDeferredValue, useState } from 'react'
import { usePeople } from '../../app/queries.ts'
import { TextField } from '../../ui/Field.tsx'
import { count } from '../../ui/format.ts'
import { Waiting } from '../../ui/Notice.tsx'
import { MoreButton } from '../../ui/Page.tsx'

/** Chooses who may read something. Admins are left out, because they can read everything. */
export function PeoplePicker({
  chosen,
  onChange,
}: {
  chosen: ReadonlySet<string>
  onChange: (next: ReadonlySet<string>) => void
}) {
  const [search, setSearch] = useState('')
  const query = usePeople(useDeferredValue(search))
  const people = query.data?.pages.flatMap((page) => page.items) ?? []
  const listed = people.filter((p) => chosen.has(p.id) || (p.role !== 'admin' && p.is_active))
  return (
    <fieldset>
      <legend className="font-semibold">People who can read it</legend>
      <p className="mb-2 text-muted">
        {chosen.size === 0 ? 'Nobody yet' : `${count(chosen.size, 'person', 'people')} chosen`}.
        Admins can always read everything.
      </p>
      <TextField
        label="Search people"
        type="search"
        maxLength={100}
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        onKeyDown={(event) => event.key === 'Enter' && event.preventDefault()}
      />
      <div className="mt-2 max-h-64 overflow-y-auto rounded-md border border-line p-3">
        {!query.data && <Waiting query={query} what="people" />}
        {query.data && listed.length === 0 && <p className="text-muted">Nobody to choose.</p>}
        {listed.map((person) => (
          <label key={person.id} className="flex items-baseline gap-2 py-1">
            <input
              type="checkbox"
              checked={chosen.has(person.id)}
              onChange={(event) => {
                const next = new Set(chosen)
                if (event.target.checked) next.add(person.id)
                else next.delete(person.id)
                onChange(next)
              }}
            />
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {person.display_name} <span className="text-muted">{person.email}</span>
              {!person.is_active && <span className="text-muted"> (deactivated)</span>}
            </span>
          </label>
        ))}
        <MoreButton query={query} />
      </div>
    </fieldset>
  )
}
