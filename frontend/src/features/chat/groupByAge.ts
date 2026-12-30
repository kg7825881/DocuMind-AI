/** Newest first in, newest first out. Counts calendar days where the person is. */
export function groupByAge<T extends { created_at: string }>(
  items: T[],
  now = new Date(),
): [name: string, items: T[]][] {
  const daysAgo = (days: number) =>
    new Date(now.getFullYear(), now.getMonth(), now.getDate() - days).getTime()
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const time = Date.parse(item.created_at)
    const name = time >= daysAgo(0) ? 'Today' : time >= daysAgo(7) ? 'Previous 7 days' : 'Older'
    groups.set(name, [...(groups.get(name) ?? []), item])
  }
  return [...groups]
}
