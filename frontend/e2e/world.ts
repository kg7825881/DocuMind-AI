import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { AxeBuilder } from '@axe-core/playwright'
import { type APIRequestContext, test as base, expect, type Page } from '@playwright/test'

export const PASSWORD = 'marble otter climbing lanterns'

export interface Person {
  name: string
  email: string
}

/** Calls the API directly, to prepare what a test needs but is not about. */
export class Api {
  private token = ''
  private readonly request: APIRequestContext

  constructor(request: APIRequestContext) {
    this.request = request
  }

  async signIn({ email }: Person) {
    const answer = await this.post('/auth/login', { email, password: PASSWORD })
    this.token = String(answer['access_token'])
  }

  post(path: string, data: unknown) {
    return this.send('POST', path, { data })
  }

  put(path: string, data: unknown) {
    return this.send('PUT', path, { data })
  }

  delete(path: string) {
    return this.send('DELETE', path, {})
  }

  get(path: string) {
    return this.send('GET', path, {})
  }

  /** Uploads a file and waits until it can be searched. */
  async upload(collection: string, name: string, content: string | Buffer, mimeType: string) {
    const document = await this.send('POST', '/documents', {
      multipart: {
        collection_id: collection,
        file: { name, mimeType, buffer: Buffer.from(content) },
      },
    })
    await expect
      .poll(async () => (await this.get(`/documents/${document['id']}`))['active_version'], {
        timeout: 90_000,
      })
      .toBe(1)
    return String(document['id'])
  }

  private async send(method: string, path: string, options: object) {
    const response = await this.request.fetch(`/api/v1${path}`, {
      method,
      headers: { Authorization: `Bearer ${this.token}`, 'Idempotency-Key': randomUUID() },
      ...options,
    })
    expect(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`).toBe(
      true,
    )
    const text = await response.text()
    return (text ? JSON.parse(text) : {}) as Record<string, unknown>
  }
}

export interface World {
  admin: Person
  member: Person
  api: Api
  /** Open to everyone, with one document. */
  handbook: { collection: string; document: string }
  /** Open to admins only, with one document. */
  salaries: { collection: string; document: string }
}

const LONG =
  'The archive is a long story about lanterns, and it goes on for quite a while so that ' +
  'there is time to stop it, past the first shelf, past the second shelf, past the third ' +
  'shelf, around the corner, down the stairs, through the cellar and the garden, over the ' +
  'bridge, along the river, across the meadow, into the forest, up the hill, and back home.'

export const HANDBOOK = `# Handbook\n\n## Refunds\n\nRefunds take 30 days.\n\n## Parking\n\nParking is free.\n\n## Archive\n\n${LONG}\n`

/** An organization for each group of tests, created the way an operator does. */
export function createOrganization(): { admin: Person; name: string; link: string } {
  const name = `Browser ${randomUUID().slice(0, 8)}`
  const email = `admin-${randomUUID().slice(0, 8)}@example.com`
  const output = execFileSync(
    'make',
    ['-s', 'organization', `NAME=${name}`, `ADMIN=${email}`],
    { cwd: new URL('../..', import.meta.url), encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] },
  )
  const link = /http\S+#\S+/.exec(output)?.[0]
  if (!link) throw new Error(`No link in: ${output}`)
  return { admin: { name: 'Ada Admin', email }, name, link }
}

export const test = base.extend<{ errors: string[] }, { world: World }>({
  world: [
    async ({ playwright }, use, info) => {
      const baseURL = info.project.use.baseURL ?? ''
      // The server refuses requests that change something and come from elsewhere.
      const options = { baseURL, extraHTTPHeaders: { Origin: baseURL } }
      const request = await playwright.request.newContext(options)
      const api = new Api(request)
      const { admin, link } = createOrganization()
      const join = (token: string, name: string) =>
        api.post('/auth/invites/accept', { token, password: PASSWORD, display_name: name })
      await join(link.split('#')[1] ?? '', admin.name)
      await api.signIn(admin)

      const member = { name: 'Max Member', email: `member-${admin.email}` }
      const invite = await api.post('/users/invites', { email: member.email, role: 'user' })
      await join(String(invite['token']), member.name)

      const prepare = async (name: string, visibility: string, text: string) => {
        const collection = await api.post('/collections', { name, visibility })
        const id = String(collection['id'])
        const file = `${name.toLowerCase()}.md`
        return { collection: id, document: await api.upload(id, file, text, 'text/markdown') }
      }
      const [handbook, salaries] = await Promise.all([
        prepare('Handbook', 'organization', HANDBOOK),
        prepare('Salaries', 'restricted', '# Salaries\n\nThe director earns 9000 euros.\n'),
      ])
      await use({ admin, member, api, handbook, salaries })
      await request.dispose()
    },
    { scope: 'worker', timeout: 180_000 },
  ],

  /** Fails any test during which the page reported an error, such as a blocked resource. */
  errors: [
    async ({ page }, use) => {
      const errors: string[] = []
      page.on('pageerror', (error) => errors.push(String(error)))
      page.on('console', (message) => {
        // The browser itself logs refused requests, for example for a wrong password.
        const isRefusal = message.text().startsWith('Failed to load resource')
        if (message.type() === 'error' && !isRefusal) errors.push(message.text())
      })
      await use(errors)
      expect(errors).toEqual([])
    },
    { auto: true },
  ],
})

export async function signIn(page: Page, person: Person, path = '/') {
  await page.goto(path)
  await page.getByLabel('Email').fill(person.email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('navigation', { name: 'Main', includeHidden: true })).toBeAttached()
}

/** WCAG 2.1 A and AA, as far as a machine can check it, in light and dark. */
export async function expectAccessible(page: Page) {
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme })
    const { violations } = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'best-practice'])
      .exclude('iframe') // the browser's own PDF viewer
      .analyze()
    const found = violations.map(({ id, nodes }) => ({ id, where: nodes.map((n) => n.html) }))
    expect(found, colorScheme).toEqual([])
  }
  await page.emulateMedia({ colorScheme: 'light' })
}

export { expect }
