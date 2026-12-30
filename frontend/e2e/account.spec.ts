import { createOrganization, expect, expectAccessible, PASSWORD, signIn, test } from './world.ts'

test('someone joins with a link, signs in, and stays signed in', async ({ page }) => {
  const { admin, link } = createOrganization()
  const sent: string[] = []
  page.on('request', (request) => sent.push(request.url()))

  await page.goto(link)
  await expect(page.getByRole('heading', { name: 'Create your account' })).toBeVisible()
  await expectAccessible(page)
  await page.getByLabel('Your name').fill(admin.name)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()

  await expect(page.getByText('Your account is ready')).toBeVisible()
  expect(page.url(), 'the used token is gone from the address').not.toContain('#')
  expect(sent.join(), 'the token is never part of a request address').not.toContain(
    link.split('#')[1],
  )
  await expectAccessible(page)

  await page.getByLabel('Email').fill(admin.email)
  await page.getByLabel('Password').fill('not the right password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()

  // A new organization is led to its first step.
  await expect(page.getByText('There are no documents for you yet')).toBeVisible()
  await page.reload()
  await expect(page.getByRole('link', { name: admin.name })).toBeVisible()

  await page.goto(link)
  await page.reload()
  await page.getByLabel('Your name').fill('Someone else')
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('alert'), 'a link works once').toBeVisible()
})

test('signing out ends the session', async ({ page, world }) => {
  await signIn(page, world.member, '/account')
  await expect(page.getByRole('heading', { name: 'Your account' })).toBeVisible()
  await expectAccessible(page)
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
})

test('an expired token is renewed without the person noticing', async ({ page, world }) => {
  await signIn(page, world.member)
  let refused = 0
  await page.route(/\/api\/v1\/documents(\?|$)/, async (route) => {
    if (refused++ === 0) await route.fulfill({ status: 401, json: { code: 'token_expired' } })
    else await route.continue()
  })
  await page.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('link', { name: 'handbook', exact: true })).toBeVisible()
  expect(refused).toBeGreaterThan(1)
})
