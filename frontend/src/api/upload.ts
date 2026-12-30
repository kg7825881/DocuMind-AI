import { ApiError } from './errors.ts'
import { currentToken } from './session.ts'

/** Send a file and report how much has arrived. ``fetch`` cannot report that. */
export async function upload(
  path: string,
  form: FormData,
  options: { key: string; signal: AbortSignal; onProgress: (share: number) => void },
): Promise<void> {
  let response = await send(path, form, await currentToken(), options)
  if (response.status === 401) response = await send(path, form, await currentToken(true), options)
  if (!response.ok) throw await ApiError.from(response)
}

function send(
  path: string,
  form: FormData,
  token: string,
  { key, signal, onProgress }: Parameters<typeof upload>[2],
): Promise<Response> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest()
    request.open('POST', `/api/v1${path}`)
    request.setRequestHeader('Authorization', `Bearer ${token}`)
    // The same key for a retry, so that a file whose answer was lost is not added twice.
    request.setRequestHeader('Idempotency-Key', key)
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    request.onload = () =>
      resolve(
        new Response(request.status === 204 ? null : request.responseText, {
          status: request.status,
        }),
      )
    request.onerror = () => reject(new TypeError('The connection failed'))
    request.onabort = () => reject(new DOMException('Stopped', 'AbortError'))
    signal.addEventListener('abort', () => request.abort(), { once: true })
    if (signal.aborted) return request.abort()
    request.send(form)
  })
}
