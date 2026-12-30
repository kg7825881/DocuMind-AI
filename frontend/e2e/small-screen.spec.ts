import type { Page } from '@playwright/test'
import { expect, expectAccessible, signIn, test } from './world.ts'

// 320 pixels is a normal window at 400% zoom, which WCAG asks to support.
test.use({ viewport: { width: 320, height: 640 } })

async function expectToFit(page: Page, path: string) {
  await page.goto(path)
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await expect(page.getByText(/^Loading/)).toHaveCount(0)
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow, `${path} scrolls sideways`).toBe(0)
  await expectAccessible(page)
}

test('everything fits a small screen', async ({ page, world }) => {
  await signIn(page, world.admin)
  const paths = ['/', '/documents', '/collections', '/people', '/overview', '/activity', '/account']
  paths.push(`/documents/${world.handbook.document}`, `/documents/${world.handbook.document}/file`)
  for (const path of paths) await expectToFit(page, path)

  await page.getByRole('button', { name: 'Menu' }).click()
  await page.getByRole('link', { name: 'Ask a question' }).click()
  await expect(page.getByRole('link', { name: 'People' }), 'the menu closed').toBeHidden()
  await page.getByLabel('Ask a question').fill('Is parking free?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await page.getByRole('button', { name: 'Source 1: handbook' }).click()
  await expect(page.getByRole('dialog')).toContainText('Parking is free.')
  await expectAccessible(page)
})

test('the chat for members fits a small screen', async ({ page, world }) => {
  await signIn(page, world.member)
  for (const path of ['/', '/documents', '/account']) await expectToFit(page, path)

  await page.goto('/')
  await page.getByLabel('Ask a question').fill('Is parking free?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Helpful', exact: true })).toBeVisible()
  await expectToFit(page, new URL(page.url()).pathname)

  await page.getByRole('button', { name: 'Menu' }).click()
  await expect(page.getByRole('link', { name: 'Is parking free?' })).toBeVisible()
  await page.getByRole('button', { name: world.member.name }).click()
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeInViewport()
  await expectAccessible(page)
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'New chat' }).click()
  await expect(page.getByLabel('Ask a question'), 'the menu closed').toBeVisible()
})
