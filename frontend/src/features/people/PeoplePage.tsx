import { useInfiniteQuery, useMutation } from '@tanstack/react-query'
import { type FormEvent, useDeferredValue, useState } from 'react'
import { api, body, type Invite, type OneTimeLink, paged, type Role, type User } from '../../api/client.ts'
import { explain } from '../../api/errors.ts'
import { queryClient, useMe, usePeople } from '../../app/queries.ts'
import { Button } from '../../ui/Button.tsx'
import { CopyLink } from '../../ui/CopyLink.tsx'
import { ConfirmDialog, Dialog } from '../../ui/Dialog.tsx'
import { SelectField, TextField } from '../../ui/Field.tsx'
import { formatTime } from '../../ui/format.ts'
import { Problem, Waiting } from '../../ui/Notice.tsx'
import { MoreButton, Page, Section, Table } from '../../ui/Page.tsx'
import { useToast } from '../../ui/toast.tsx'

const roleName = (role: Role | null) => (role === 'admin' ? 'Admin' : 'Member')

const peopleChanged = () =>
  Promise.all([
    queryClient.invalidateQueries({ queryKey: ['people'] }),
    queryClient.invalidateQueries({ queryKey: ['invites'] }),
    queryClient.invalidateQueries({ queryKey: ['me'] }),
  ])

type Asking = { what: 'role' | 'active' | 'reset'; person: User } | { what: 'invite' } | null

export function PeoplePage() {
  const me = useMe()
  const toast = useToast()
  const [search, setSearch] = useState('')
  const [asking, setAsking] = useState<Asking>(null)
  const [resetLink, setResetLink] = useState<OneTimeLink | null>(null)
  const query = usePeople(useDeferredValue(search))
  const people = query.data?.pages.flatMap((page) => page.items) ?? []
  const close = () => setAsking(null)

  async function change(person: User, next: { role?: Role; is_active?: boolean }) {
    await api.PATCH('/api/v1/users/{user_id}', {
      params: { path: { user_id: person.id } },
      body: next,
    })
    toast('Saved')
    await peopleChanged()
  }

  return (
    <Page
      title="People"
      actions={
        <Button variant="primary" onClick={() => setAsking({ what: 'invite' })}>
          Invite someone
        </Button>
      }
    >
      <Invites />
      <Section title="Members">
        <TextField
          label="Search by name or email"
          type="search"
          maxLength={100}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          className="mb-4 max-w-sm"
        />
        {!query.data && <Waiting query={query} what="people" />}
        {query.data && people.length === 0 && <p>Nobody matches this search.</p>}
        {people.length > 0 && (
          <Table label="Members">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Role</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {people.map((person) => (
                <tr key={person.id}>
                  <th scope="row" className="min-w-48 font-normal [overflow-wrap:anywhere]">
                    <span className="font-semibold">{person.display_name}</span>
                    {person.id === me.data?.id && ' (you)'}
                    <span className="block text-muted">{person.email}</span>
                  </th>
                  <td className="whitespace-nowrap">
                    {roleName(person.role)}
                    {!person.is_active && <span className="block text-bad">Deactivated</span>}
                  </td>
                  <td>
                    <div className="-ml-2 flex flex-wrap gap-x-2">
                      {person.is_active && (
                        <>
                          <Button
                            variant="quiet"
                            onClick={() => setAsking({ what: 'role', person })}
                          >
                            {person.role === 'admin' ? 'Make member' : 'Make admin'}
                          </Button>
                          <Button
                            variant="quiet"
                            onClick={() => setAsking({ what: 'reset', person })}
                          >
                            Reset password
                          </Button>
                        </>
                      )}
                      <Button
                        variant="quiet"
                        onClick={() => setAsking({ what: 'active', person })}
                      >
                        {person.is_active ? 'Deactivate' : 'Reactivate'}
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
        <MoreButton query={query} />
      </Section>
      {asking?.what === 'invite' && <InviteDialog onClose={close} />}
      {asking?.what === 'role' && (
        <ConfirmDialog
          title={
            asking.person.role === 'admin'
              ? `Make ${asking.person.display_name} a member?`
              : `Make ${asking.person.display_name} an admin?`
          }
          action={asking.person.role === 'admin' ? 'Make member' : 'Make admin'}
          variant="primary"
          onConfirm={() =>
            change(asking.person, { role: asking.person.role === 'admin' ? 'user' : 'admin' })
          }
          onClose={close}
        >
          <p>
            {asking.person.role === 'admin'
              ? 'They will read only what is open to them, and no longer manage anything.'
              : 'Admins can read every document, manage people and see this organization’s usage.'}
          </p>
        </ConfirmDialog>
      )}
      {asking?.what === 'active' && (
        <ConfirmDialog
          title={`${asking.person.is_active ? 'Deactivate' : 'Reactivate'} ${asking.person.display_name}?`}
          action={asking.person.is_active ? 'Deactivate' : 'Reactivate'}
          variant={asking.person.is_active ? 'danger' : 'primary'}
          onConfirm={() => change(asking.person, { is_active: !asking.person.is_active })}
          onClose={close}
        >
          <p>
            {asking.person.is_active
              ? 'They are signed out everywhere at once. Their conversations are kept, and you can reactivate them later.'
              : 'They can sign in again with their old password and read what they could before.'}
          </p>
        </ConfirmDialog>
      )}
      {asking?.what === 'reset' && (
        <ConfirmDialog
          title={`Reset the password of ${asking.person.display_name}?`}
          action="Create link"
          variant="primary"
          onConfirm={async () => {
            setResetLink(
              await body(
                api.POST('/api/v1/users/{user_id}/password-reset', {
                  params: { path: { user_id: asking.person.id } },
                }),
              ),
            )
          }}
          onClose={close}
        >
          <p>
            You get a link to send them, valid for 24 hours. Their old password keeps working until
            they use it.
          </p>
        </ConfirmDialog>
      )}
      {resetLink && (
        <Dialog title="Send this link" onClose={() => setResetLink(null)}>
          <LinkToSend link={resetLink} path="/reset" />
        </Dialog>
      )}
    </Page>
  )
}

function LinkToSend({ link, path }: { link: OneTimeLink; path: '/join' | '/reset' }) {
  return (
    <div className="space-y-4">
      <p>
        Send it to {link.email} yourself, for example in a private message. DocuMind does not send
        email. It works once, until {formatTime(link.expires_at)}, and is not shown again.
      </p>
      <CopyLink label="Link" link={`${location.origin}${path}#${link.token}`} />
    </div>
  )
}

function InviteDialog({ onClose }: { onClose: () => void }) {
  const invite = useMutation({
    mutationFn: (values: { email: string; role: Role }) =>
      body(api.POST('/api/v1/users/invites', { body: values })),
    onSuccess: peopleChanged,
  })
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    invite.mutate({ email: String(form.get('email')), role: form.get('role') as Role })
  }
  if (invite.data) {
    return (
      <Dialog title="Send this link" onClose={onClose}>
        <LinkToSend link={invite.data} path="/join" />
      </Dialog>
    )
  }
  return (
    <Dialog title="Invite someone" onClose={onClose}>
      <form onSubmit={submit} className="space-y-4">
        <TextField label="Email" name="email" type="email" maxLength={254} required />
        <SelectField
          label="Role"
          name="role"
          defaultValue="user"
          hint="Members read what is open to them. Admins read and manage everything."
        >
          <option value="user">Member</option>
          <option value="admin">Admin</option>
        </SelectField>
        {invite.isError && <Problem>{explain(invite.error)}</Problem>}
        <Button type="submit" variant="primary" disabled={invite.isPending}>
          Create link
        </Button>
      </form>
    </Dialog>
  )
}

function Invites() {
  const toast = useToast()
  const [cancelling, setCancelling] = useState<Invite | null>(null)
  const query = useInfiniteQuery({
    queryKey: ['invites'],
    queryFn: ({ pageParam }) =>
      body(api.GET('/api/v1/users/invites', { params: { query: { cursor: pageParam } } })),
    ...paged,
  })
  const invites = query.data?.pages.flatMap((page) => page.items) ?? []
  if (query.isError) return <Waiting query={query} what="invites" />
  if (invites.length === 0) return null
  return (
    <Section title="Waiting to join">
      <Table label="Open invites">
        <thead>
          <tr>
            <th scope="col">Email</th>
            <th scope="col">Role</th>
            <th scope="col">Link works until</th>
            <th scope="col">Actions</th>
          </tr>
        </thead>
        <tbody>
          {invites.map((invite) => (
            <tr key={invite.id}>
              <th scope="row" className="font-normal [overflow-wrap:anywhere]">
                {invite.email}
              </th>
              <td>{roleName(invite.role)}</td>
              <td>{formatTime(invite.expires_at)}</td>
              <td>
                <Button variant="quiet" className="-ml-2" onClick={() => setCancelling(invite)}>
                  Cancel invite
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </Table>
      <MoreButton query={query} />
      {cancelling && (
        <ConfirmDialog
          title={`Cancel the invite for ${cancelling.email}?`}
          action="Cancel invite"
          onConfirm={async () => {
            await api.DELETE('/api/v1/users/invites/{invite_id}', {
              params: { path: { invite_id: cancelling.id } },
            })
            toast('Invite cancelled')
            await peopleChanged()
          }}
          onClose={() => setCancelling(null)}
        >
          <p>The link stops working. You can invite them again later.</p>
        </ConfirmDialog>
      )}
    </Section>
  )
}
