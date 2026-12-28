/** Resolves when the API is ready to serve requests, and rejects otherwise. */
export async function fetchReadiness(signal?: AbortSignal): Promise<true> {
  const response = await fetch('/health/ready', { signal, cache: 'no-store' })
  if (!response.ok) throw new Error(`Service not ready (${response.status})`)
  return true
}
