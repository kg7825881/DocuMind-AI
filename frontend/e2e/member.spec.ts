import type { Page } from '@playwright/test'
import { expect, expectAccessible, signIn, test } from './world.ts'

const choice = (page: Page) => page.getByRole('button', { name: /^Search in/ })

test('a member has a chat, a history and a profile, and nothing for admins', async ({
  page,
  world,
}) => {
  await signIn(page, world.member)
  const pages = page.getByRole('navigation', { name: 'Main' }).getByRole('link')
  await expect(pages).toHaveText(['New chat', 'Documents'])
  await expect(page.getByLabel('Ask a question')).toBeFocused()

  await page.getByRole('button', { name: world.member.name }).click()
  await expect(page.getByText(world.member.email)).toBeVisible()
  await expectAccessible(page)
  await page.keyboard.press('Escape')
  await expect(page.getByText(world.member.email)).toBeHidden()
  await page.getByRole('button', { name: world.member.name }).click()
  await page.getByRole('link', { name: 'Your account' }).click()
  await expect(page.getByRole('heading', { name: 'Your account' })).toBeVisible()
  await expect(page.getByText(world.member.email), 'the menu closed').toHaveCount(2)
  await expect(page.getByRole('link', { name: 'Your account' })).toBeHidden()

  await page.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('link', { name: 'handbook', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: /upload/i })).toHaveCount(0)
  await page.getByRole('link', { name: 'handbook', exact: true }).click()
  await page.getByRole('link', { name: 'Ask about this document' }).click()
  await expect(choice(page)).toHaveText(/handbook/)

  await page.getByRole('button', { name: world.member.name }).click()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
})

test('a member chooses which documents are searched, and changes it later', async ({
  page,
  world,
}) => {
  const badges = await world.api.upload(
    world.handbook.collection,
    'badges.md',
    '# Badges\n\nThe badge colour is blue.\n',
    'text/markdown',
  )
  await signIn(page, world.member)
  await choice(page).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('checkbox', { name: /badges/ })).toBeVisible()
  await expect(dialog.getByRole('checkbox', { name: /salaries/ }), 'closed to them').toHaveCount(0)
  await expectAccessible(page)
  await dialog.getByLabel('Search titles').fill('badg')
  await expect(dialog.getByRole('checkbox')).toHaveCount(1)
  await dialog.getByRole('checkbox', { name: /badges/ }).check()
  await dialog.getByRole('button', { name: 'Search 1 document' }).click()
  await expect(choice(page)).toHaveText(/badges/)

  await page.getByLabel('Ask a question').fill('How long do refunds take?')
  await page.keyboard.press('Enter')
  await expect(page.getByText('Try other words'), 'the answer is elsewhere').toBeVisible()
  await expect(page.getByLabel('Ask a follow-up question')).toBeFocused()

  await choice(page).click()
  await expect(dialog.getByRole('checkbox', { name: /badges/ })).toBeChecked()
  await dialog.getByRole('checkbox', { name: /handbook/ }).check()
  await dialog.getByRole('checkbox', { name: /badges/ }).uncheck()
  await dialog.getByRole('button', { name: 'Search 1 document' }).click()
  await expect(choice(page)).toHaveText(/handbook/)
  await page.getByLabel('Ask a follow-up question').fill('How long do refunds take?')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('article').last()).toContainText('Refunds take 30 days.')
  await page.reload()
  await expect(choice(page), 'the choice is saved').toHaveText(/handbook/)
  await expectAccessible(page)

  await page.getByRole('link', { name: 'New chat' }).click()
  await expect(choice(page)).toHaveText(/All documents/)
  await expect(page.getByLabel('Ask a question')).toBeFocused()

  // A chosen document that is taken away is not silently replaced by all the others.
  await page.goto(`/?document=${badges}`)
  await page.getByLabel('Ask a question').fill('Which badge colour?')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('article')).toContainText('The badge colour is blue.')
  await world.api.delete(`/documents/${badges}`)
  await page.reload()
  await expect(page.getByText('no longer open to you. Choose others')).toBeVisible()
})
