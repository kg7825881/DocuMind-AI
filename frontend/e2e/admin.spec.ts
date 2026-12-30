import { expect, expectAccessible, PASSWORD, signIn, test } from './world.ts'

test('an admin invites someone, who then joins', async ({ page, browser, world }) => {
  const email = `new-${world.admin.email}`
  await signIn(page, world.admin, '/people')
  await page.getByRole('button', { name: 'Invite someone' }).click()
  await page.getByRole('dialog').getByLabel('Email').fill(email)
  await expectAccessible(page)
  await page.getByRole('button', { name: 'Create link' }).click()
  const link = await page.getByLabel('Link', { exact: true }).inputValue()
  await page.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('region', { name: 'Open invites' })).toContainText(email)
  await expectAccessible(page)

  const theirs = await browser.newContext()
  const other = await theirs.newPage()
  await other.goto(link)
  await other.getByLabel('Your name').fill('Nora New')
  await other.getByLabel('Password').fill(PASSWORD)
  await other.getByRole('button', { name: 'Create account' }).click()
  await signIn(other, { name: 'Nora New', email })
  await expect(other.getByRole('link', { name: 'People' }), 'members manage nothing').toBeHidden()

  await page.reload()
  const row = page.getByRole('row', { name: /Nora New/ })
  await row.getByRole('button', { name: 'Reset password' }).click()
  await page.getByRole('button', { name: 'Create link' }).click()
  await expect(page.getByLabel('Link', { exact: true })).toHaveValue(/\/reset#/)
  await page.getByRole('button', { name: 'Close' }).click()

  await row.getByRole('button', { name: 'Deactivate' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Deactivate' }).click()
  await expect(row).toContainText('Deactivated')
  await other.getByRole('link', { name: 'Documents' }).click()
  await expect(other.getByRole('heading', { name: 'Sign in' })).toBeVisible()
  await theirs.close()
})

test('the last admin cannot step down', async ({ page, world }) => {
  await signIn(page, world.admin, '/people')
  await page.getByRole('row', { name: /Ada Admin/ }).getByRole('button', { name: 'Make member' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Make member' }).click()
  await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible()
})

test('a collection is created, opened to someone, and deleted', async ({ page, world }) => {
  await signIn(page, world.admin, '/collections')
  await page.getByRole('button', { name: 'New collection' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Name', { exact: true }).fill('Contracts')
  await dialog.getByLabel('Search people').fill('max')
  await dialog.getByLabel(/Max Member/).check()
  await expectAccessible(page)
  await dialog.getByRole('button', { name: 'Create collection' }).click()
  await expect(page.getByRole('heading', { name: 'Contracts', exact: true })).toBeVisible()
  await expectAccessible(page)

  await page.getByRole('button', { name: 'Edit Contracts' }).click()
  await expect(dialog.getByLabel(/Max Member/)).toBeChecked()
  await dialog.getByLabel('Everyone in the organization').check()
  await dialog.getByRole('button', { name: 'Save collection' }).click()
  await expect(dialog).toBeHidden()

  await page.getByRole('button', { name: 'Delete Contracts' }).click()
  await dialog.getByRole('button', { name: 'Delete collection' }).click()
  await expect(page.getByRole('heading', { name: 'Contracts', exact: true })).toBeHidden()
  await page.getByRole('button', { name: 'Delete Handbook' }).click()
  await dialog.getByRole('button', { name: 'Delete collection' }).click()
  await expect(dialog.getByRole('alert'), 'it still has documents').toBeVisible()
})

test('the overview and activity show what happened', async ({ page, world }) => {
  await signIn(page, world.admin)
  await page.getByLabel('Ask a question').fill('Is parking free?')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'Helpful', exact: true })).toBeVisible()

  await page.getByRole('link', { name: 'Overview' }).click()
  await expect(page.getByText('Answering model')).toBeVisible()
  await expect(page.getByText('Not responding')).toBeHidden()
  await expect(page.getByText('Questions per day').first()).toBeVisible()
  await expect(page.getByText('Most cited documents')).toBeVisible()
  await expectAccessible(page)

  await page.getByRole('link', { name: 'Activity' }).click()
  await expect(page.getByRole('row', { name: /Uploaded a document/ }).first()).toBeVisible()
  await expectAccessible(page)
})
