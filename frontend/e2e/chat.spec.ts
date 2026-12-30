import { expect, expectAccessible, signIn, test } from './world.ts'

test('a member asks, checks the source and rates the answer', async ({ page, world }) => {
  await signIn(page, world.member)
  await expectAccessible(page)
  await page.getByLabel('Ask a question').fill('How long do refunds take?')
  await page.keyboard.press('Enter')

  const answer = page.getByRole('article')
  await expect(answer.getByText('Refunds take 30 days.')).toBeVisible()
  await expect(page).toHaveURL(/\/chat\//)
  await expect(answer.getByRole('button', { name: 'Helpful', exact: true })).toBeVisible()
  await expect(
    page.getByRole('navigation', { name: 'Conversations' }).getByText('How long do refunds take?'),
  ).toBeVisible()
  await expectAccessible(page)

  await answer.getByRole('button', { name: 'Source 1: handbook' }).click()
  const source = page.getByRole('dialog').or(page.getByRole('complementary', { name: 'Source' }))
  await expect(source.getByRole('blockquote')).toHaveText('Refunds take 30 days.')
  await expectAccessible(page)
  await page.keyboard.press('Escape')
  await expect(source).toBeHidden()
  await expect(answer.getByRole('button', { name: 'Source 1: handbook' })).toBeFocused()

  await answer.getByRole('button', { name: 'Not helpful' }).click()
  await answer.getByLabel('What was wrong?').fill('It should say working days.')
  await answer.getByRole('button', { name: 'Send comment' }).click()
  await expect(answer.getByText('Thanks, noted.')).toBeVisible()
  await page.reload()
  await expect(answer.getByRole('button', { name: 'Not helpful' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )

  await answer.getByRole('button', { name: 'Source 1: handbook' }).click()
  await source.getByRole('link', { name: 'Open in the document' }).click()
  await expect(page.locator('mark')).toContainText('Refunds take 30 days.')
  await expect(page.locator('mark')).toBeInViewport()
  await expectAccessible(page)
})

test('an answer can be stopped, and asked again', async ({ page, world }) => {
  await signIn(page, world.member)
  await page.getByLabel('Ask a question').fill('Long story about lanterns in the archive?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('article').getByText('The archive is a long')).toBeVisible()
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('This answer was stopped')).toBeVisible()
  await expect(page.getByRole('article')).not.toContainText('back home')
  await page.getByRole('button', { name: 'Ask again' }).click()
  await expect(page.getByRole('article')).toHaveCount(2)
  await expect(page.getByRole('article').last()).toContainText('back home')
})

test('an answer keeps coming while another page is open', async ({ page, world }) => {
  await signIn(page, world.member)
  await page.getByLabel('Ask a question').fill('Long story about lanterns in the archive?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('article').getByText('The archive is')).toBeVisible()
  await page.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('article')).toContainText('back home')
  await expect(page.getByText('This answer was stopped')).toBeHidden()
})

test('nobody gets an answer from a document that is closed to them', async ({ page, world }) => {
  await signIn(page, world.member)
  await page.getByLabel('Ask a question').fill('How much does the director earn?')
  await page.keyboard.press('Enter')
  await expect(page.getByText('Try other words')).toBeVisible()
  await expect(page.getByRole('main')).not.toContainText('9000')

  await page.goto(`/documents/${world.salaries.document}`)
  await expect(page.getByRole('heading', { name: 'Document not found' })).toBeVisible()
  await page.goto('/people')
  await expect(page.getByRole('heading', { name: 'Admins only' })).toBeVisible()
})

test('a refused question comes back, so that it can be sent later', async ({ page, world }) => {
  await signIn(page, world.member)
  await page.route('**/messages', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 503, json: { code: 'unavailable', title: 'Unavailable' } })
      : route.continue(),
  )
  await page.getByLabel('Ask a question').fill('Is parking free?')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page.getByLabel('Ask a question')).toHaveValue('Is parking free?')
})

test('conversations can be renamed and deleted', async ({ page, world }) => {
  await signIn(page, world.member)
  await page.getByLabel('Ask a question').fill('Is parking free?')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Helpful', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Rename' }).click()
  await page.getByRole('textbox', { name: 'Name' }).fill('Cars')
  await page.getByRole('button', { name: 'Save name' }).click()
  await expect(page.getByRole('heading', { name: 'Cars', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('button', { name: 'Delete conversation' }).click()
  await expect(page.getByRole('heading', { name: 'What do you need to know?' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Cars' })).toBeHidden()
})
