import { useSyncExternalStore } from 'react'
import { ApiError } from './errors.ts'

/**
 * The signed-in session.
 *
 * The access token lives only in this variable, never in browser storage, where any
 * injected script could read it later. After a reload, the refresh cookie, which scripts
 * cannot read at all, gives a new one.
 */
let accessToken: string | null = null
let userId: string | null = null

export type SessionState = 'starting' | 'signed-in' | 'signed-out' | 'unreachable'
let state: SessionState = 'starting'

const listeners = new Set<() => void>()
const endListeners = new Set<() => void>()

function become(next: SessionState) {
  if (next === state) return
  state = next
  for (const listener of listeners) listener()
}

export function useSession(): SessionState {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => state,
  )
}

/** Runs whenever a session ends, to forget everything that belonged to it. */
export function onSessionEnd(listener: () => void) {
  endListeners.add(listener)
}

function end() {
  accessToken = null
  userId = null
  for (const listener of endListeners) listener()
  become('signed-out')
}

/** The user ID inside a token. Not verified: the server does that. */
function ownerOf(token: string): string | null {
  try {
    const payload = token.split('.')[1] ?? ''
    const claims: unknown = JSON.parse(atob(payload.replaceAll('-', '+').replaceAll('_', '/')))
    return typeof claims === 'object' && claims && 'sub' in claims ? String(claims.sub) : null
  } catch {
    return null
  }
}

function accept(token: string) {
  const owner = ownerOf(token)
  // Someone else signed in from another tab and the browser has one cookie for both.
  // Drop everything shown for the previous person before using the new token.
  if (userId !== null && owner !== userId) {
    end()
    location.replace('/')
    return
  }
  accessToken = token
  userId = owner
  become('signed-in')
}

let refreshing: Promise<boolean> | null = null

/** Returns whether there is a session. Throws if that could not be found out. */
function refresh(): Promise<boolean> {
  // Shared by all requests waiting for it, because each refresh replaces the cookie.
  refreshing ??= (async () => {
    const response = await fetch('/api/v1/auth/refresh', { method: 'POST' })
    if (response.status === 401) {
      end()
      return false
    }
    if (!response.ok) throw await ApiError.from(response)
    accept(((await response.json()) as { access_token: string }).access_token)
    return true
  })().finally(() => {
    refreshing = null
  })
  return refreshing
}

/** Continue the session from before a reload, if there is one. */
export async function resume() {
  try {
    await refresh()
  } catch {
    become('unreachable')
  }
}

export async function signIn(email: string, password: string) {
  const response = await fetch('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  })
  if (!response.ok) throw await ApiError.from(response)
  accept(((await response.json()) as { access_token: string }).access_token)
}

/** Throws, and stays signed in, if the server cannot be told. */
export async function signOut() {
  const response = await fetch('/api/v1/auth/logout', { method: 'POST' })
  if (!response.ok) throw await ApiError.from(response)
  end()
}

export async function signOutEverywhere() {
  await authorizedFetch(new Request('/api/v1/auth/logout-all', { method: 'POST' }))
  end()
}

/** A token for requests that cannot use ``authorizedFetch``. */
export async function currentToken(renew = false): Promise<string> {
  if ((accessToken === null || renew) && !(await refresh())) throw ApiError.signedOut()
  return accessToken ?? ''
}

/** Sends the token, renews it once if it has expired, and throws unless it succeeded. */
export async function authorizedFetch(request: Request): Promise<Response> {
  const send = async (renew: boolean) => {
    const attempt = request.clone() // a body can be sent only once
    attempt.headers.set('Authorization', `Bearer ${await currentToken(renew)}`)
    return fetch(attempt)
  }
  let response = await send(false)
  if (response.status === 401) response = await send(true)
  if (response.status === 401) end()
  if (!response.ok) throw await ApiError.from(response)
  return response
}
