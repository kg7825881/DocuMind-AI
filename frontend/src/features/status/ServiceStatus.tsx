import { useQuery } from '@tanstack/react-query'
import { fetchReadiness } from '../../lib/health.ts'

const states = {
  pending: { label: 'Checking the service…', dot: 'bg-slate-400' },
  success: { label: 'Service is ready', dot: 'bg-emerald-600' },
  error: { label: 'Service is unavailable. Checking again automatically.', dot: 'bg-red-600' },
}

export function ServiceStatus() {
  const { status } = useQuery({
    queryKey: ['readiness'],
    queryFn: ({ signal }) => fetchReadiness(signal),
    refetchInterval: 5_000,
    retry: false,
  })
  const { label, dot } = states[status]

  return (
    <p
      role="status"
      className="mt-8 flex items-center gap-3 rounded-lg border border-slate-200 px-4 py-3 dark:border-slate-800"
    >
      <span aria-hidden="true" className={`size-2.5 rounded-full ${dot}`} />
      {label}
    </p>
  )
}
