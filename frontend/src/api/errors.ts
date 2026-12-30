interface Problem {
  title?: string
  code?: string
  request_id?: string
  errors?: { field: string; message: string }[]
}

/** A refusal from the API. ``message`` was written to be shown to people. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | undefined
  readonly retryAfterSeconds: number | undefined

  constructor(
    message: string,
    status: number,
    code: string,
    requestId?: string,
    retryAfterSeconds?: number,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.retryAfterSeconds = retryAfterSeconds
  }

  static signedOut() {
    return new ApiError('Your session has ended. Sign in again', 401, 'unauthorized')
  }

  static async from(response: Response): Promise<ApiError> {
    let problem: Problem = {}
    try {
      problem = (await response.json()) as Problem
    } catch {
      // Something in between answered, such as the proxy.
    }
    const details = problem.errors?.map((error) => error.message).join('. ')
    const retryAfter = Number(response.headers.get('Retry-After'))
    return new ApiError(
      details || problem.title || 'The service is unavailable',
      response.status,
      problem.code ?? 'unavailable',
      problem.request_id,
      retryAfter > 0 ? retryAfter : undefined,
    )
  }
}

export function hasCode(error: unknown, code: string): boolean {
  return error instanceof ApiError && error.code === code
}

/** What to tell someone about any failure. */
export function explain(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return 'The server cannot be reached. Check your connection and try again.'
  }
  const message = /[.!?]$/.test(error.message) ? error.message : `${error.message}.`
  // Only failures on our side are worth reporting, and the ID finds them in the logs.
  if (error.status >= 500 && error.requestId) return `${message} Reference: ${error.requestId}`
  if (error.code === 'too_many_attempts' && error.retryAfterSeconds) {
    const minutes = Math.ceil(error.retryAfterSeconds / 60)
    return `Too many attempts. Try again in ${minutes === 1 ? 'a minute' : `${minutes} minutes`}.`
  }
  return message
}
