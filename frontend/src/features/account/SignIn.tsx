import { type FormEvent, type ReactNode, useState } from 'react'
import { useLocation } from 'react-router'
import { explain } from '../../api/errors.ts'
import { signIn } from '../../api/session.ts'
import { Button } from '../../ui/Button.tsx'
import { TextField } from '../../ui/Field.tsx'
import { Problem } from '../../ui/Notice.tsx'

/** The frame around the forms that people see before they are signed in. */
export function Entrance({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center p-4">
      <title>{`${title} | DocuMind`}</title>
      <div className="w-full max-w-md rounded-lg bg-paper p-8">
        <p className="font-bold">DocuMind</p>
        <h1 className="mt-6 text-3xl font-bold">{title}</h1>
        {children}
      </div>
    </main>
  )
}

export function SignIn() {
  const notice = (useLocation().state as { notice?: string } | null)?.notice
  const [error, setError] = useState<unknown>(null)
  const [isBusy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      await signIn(String(form.get('email')), String(form.get('password')))
    } catch (reason) {
      setError(reason)
      setBusy(false)
    }
  }

  return (
    <Entrance title="Sign in">
      {notice && (
        <p role="status" className="mt-3">
          {notice}
        </p>
      )}
      <form onSubmit={submit} className="mt-6 space-y-4">
        <TextField label="Email" name="email" type="email" autoComplete="username" required />
        <TextField
          label="Password"
          name="password"
          type="password"
          autoComplete="current-password"
          required
        />
        {error !== null && <Problem>{explain(error)}</Problem>}
        <Button type="submit" variant="primary" className="w-full" disabled={isBusy}>
          {isBusy ? 'Signing in…' : 'Sign in'}
        </Button>
      </form>
      <p className="mt-6 text-[0.95rem] text-muted">
        No account, or forgot your password? Ask an admin in your organization for a link.
      </p>
    </Entrance>
  )
}
