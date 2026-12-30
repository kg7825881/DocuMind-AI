import { type FormEvent, useState } from 'react'
import { api } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { signOut, signOutEverywhere } from '../../api/session.ts'
import { queryClient, useMe } from '../../app/queries.ts'
import { Button } from '../../ui/Button.tsx'
import { ConfirmDialog } from '../../ui/Dialog.tsx'
import { TextField } from '../../ui/Field.tsx'
import { Problem, Waiting } from '../../ui/Notice.tsx'
import { Page, Section } from '../../ui/Page.tsx'
import { useToast } from '../../ui/toast.tsx'
import { forgetAnswers } from '../chat/answers.ts'
import { passwordHint } from './AcceptLink.tsx'

export function AccountPage() {
  const me = useMe()
  const toast = useToast()
  const [asking, setAsking] = useState<'everywhere' | 'conversations' | null>(null)
  const [error, setError] = useState<unknown>(null)
  if (!me.data) {
    return (
      <Page title="Your account">
        <Waiting query={me} what="your account" />
      </Page>
    )
  }
  const { display_name, email, organization, role } = me.data
  return (
    <Page
      title="Your account"
      actions={<Button onClick={() => signOut().catch(setError)}>Sign out</Button>}
    >
      {error !== null && <Problem className="mb-6">{explain(error)}</Problem>}
      <dl className="grid max-w-lg grid-cols-[auto_1fr] gap-x-6 gap-y-1">
        <dt className="text-muted">Name</dt>
        <dd>{display_name}</dd>
        <dt className="text-muted">Email</dt>
        <dd className="[overflow-wrap:anywhere]">{email}</dd>
        <dt className="text-muted">Organization</dt>
        <dd>{organization.name}</dd>
        <dt className="text-muted">Role</dt>
        <dd>{role === 'admin' ? 'Admin' : 'Member'}</dd>
      </dl>
      <div className="mt-10">
        <Section title="Change your password">
          <PasswordForm />
        </Section>
        <Section title="Sign out everywhere">
          <p className="mb-3 max-w-prose">
            Ends every session you have open, on this and other devices. Do this if you lost one.
          </p>
          <Button onClick={() => setAsking('everywhere')}>Sign out everywhere</Button>
        </Section>
        <Section title="Delete all conversations">
          <p className="mb-3 max-w-prose">
            Only you can see your conversations. Deleting them cannot be undone.
          </p>
          <Button variant="danger" onClick={() => setAsking('conversations')}>
            Delete all conversations
          </Button>
        </Section>
      </div>
      {asking === 'everywhere' && (
        <ConfirmDialog
          title="Sign out everywhere?"
          action="Sign out everywhere"
          variant="primary"
          onConfirm={signOutEverywhere}
          onClose={() => setAsking(null)}
        >
          <p>You will need your password to sign in again, here too.</p>
        </ConfirmDialog>
      )}
      {asking === 'conversations' && (
        <ConfirmDialog
          title="Delete all conversations?"
          action="Delete all conversations"
          onConfirm={async () => {
            await api.DELETE('/api/v1/conversations')
            forgetAnswers()
            queryClient.removeQueries({ queryKey: ['messages'] })
            await queryClient.invalidateQueries({ queryKey: ['conversations'] })
            toast('Conversations deleted')
          }}
          onClose={() => setAsking(null)}
        >
          <p>Every question and answer of yours is removed for good.</p>
        </ConfirmDialog>
      )}
    </Page>
  )
}

function PasswordForm() {
  const toast = useToast()
  const [error, setError] = useState<unknown>(null)
  const [isBusy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const values = new FormData(form)
    setBusy(true)
    setError(null)
    try {
      await api.POST('/api/v1/me/password', {
        body: {
          current_password: String(values.get('current')),
          new_password: String(values.get('new')),
        },
      })
      form.reset()
      toast('Password changed. Your other sessions have ended')
    } catch (reason) {
      setError(reason)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="max-w-md space-y-4">
      <TextField
        label="Current password"
        name="current"
        type="password"
        autoComplete="current-password"
        required
      />
      <TextField
        label="New password"
        name="new"
        type="password"
        autoComplete="new-password"
        minLength={12}
        maxLength={256}
        hint={passwordHint}
        required
      />
      {error !== null && <Problem>{explain(error)}</Problem>}
      <Button type="submit" variant="primary" disabled={isBusy}>
        Change password
      </Button>
    </form>
  )
}
