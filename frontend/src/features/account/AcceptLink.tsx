import { type FormEvent, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { ApiError, explain } from '../../api/errors.ts'
import { Button, ButtonLink } from '../../ui/Button.tsx'
import { TextField } from '../../ui/Field.tsx'
import { Problem } from '../../ui/Notice.tsx'
import { Entrance } from './SignIn.tsx'

const texts = {
  join: { title: 'Create your account', action: 'Create account', done: 'Your account is ready. Sign in.' },
  reset: { title: 'Choose a new password', action: 'Save password', done: 'Your password is saved. Sign in.' },
}

export const passwordHint = 'At least 12 characters. Several unrelated words work well.'

/** Opens a one-time link. Its token is after "#", which is never sent to any server. */
export function AcceptLink({ purpose }: { purpose: 'join' | 'reset' }) {
  const { title, action, done } = texts[purpose]
  const token = useLocation().hash.slice(1)
  const navigate = useNavigate()
  const [error, setError] = useState<unknown>(null)
  const [isBusy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      const response = await fetch('/api/v1/auth/invites/accept', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          token,
          password: form.get('password'),
          display_name: form.get('name'),
        }),
      })
      if (!response.ok) throw await ApiError.from(response)
      // Replaces this address, so that going back does not return to a used link.
      await navigate('/', { replace: true, state: { notice: done } })
    } catch (reason) {
      setError(reason)
      setBusy(false)
    }
  }

  if (!token) {
    return (
      <Entrance title="This link is incomplete">
        <p className="my-4">Copy the whole link, including everything after the # sign.</p>
        <ButtonLink to="/">Go to sign-in</ButtonLink>
      </Entrance>
    )
  }
  return (
    <Entrance title={title}>
      <form onSubmit={submit} className="mt-6 space-y-4">
        {purpose === 'join' && (
          <TextField label="Your name" name="name" autoComplete="name" maxLength={100} required />
        )}
        <TextField
          label="Password"
          name="password"
          type="password"
          autoComplete="new-password"
          minLength={12}
          maxLength={256}
          hint={passwordHint}
          required
        />
        {error !== null && <Problem>{explain(error)}</Problem>}
        <Button type="submit" variant="primary" className="w-full" disabled={isBusy}>
          {action}
        </Button>
      </form>
    </Entrance>
  )
}
