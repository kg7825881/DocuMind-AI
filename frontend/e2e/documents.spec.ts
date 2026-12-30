import { readFileSync } from 'node:fs'
import { expect, expectAccessible, HANDBOOK, signIn, test } from './world.ts'

const report = readFileSync(
  new URL('../../backend/tests/files/report.pdf', import.meta.url),
)

test('an admin uploads files, and opens a PDF at the cited page', async ({ page, world }) => {
  test.setTimeout(150_000) // reading a PDF takes a while
  await signIn(page, world.admin, '/documents')
  await expect(page.getByRole('link', { name: 'salaries', exact: true })).toBeVisible()
  await expectAccessible(page)
  await page.getByRole('button', { name: 'Upload documents' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Collection').selectOption('Handbook')
  await dialog.getByLabel(/Drop files here/).setInputFiles([
    { name: 'Annual report.pdf', mimeType: 'application/pdf', buffer: report },
    { name: 'prices.csv', mimeType: 'text/csv', buffer: Buffer.from('Item,Price\nLamp,20\nSofa,900\n') },
    { name: 'broken.pdf', mimeType: 'application/pdf', buffer: Buffer.from('not a PDF') },
  ])
  await expectAccessible(page)
  await dialog.getByRole('button', { name: 'Upload 3 files' }).click()
  await expect(dialog.getByText('Uploaded')).toHaveCount(2)
  await expect(dialog.getByRole('alert')).toHaveCount(1)
  await dialog.getByRole('button', { name: 'Done' }).click()

  // The list follows the processing by itself.
  const row = page.getByRole('row', { name: /Annual report/ })
  await expect(row.getByText('Ready')).toBeVisible({ timeout: 90_000 })
  await expect(page.getByRole('row', { name: /prices/ }).getByText('Ready')).toBeVisible()

  await page.getByRole('link', { name: 'Ask a question' }).click()
  await page.getByLabel('Ask a question').fill('Which table compares both regions?')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: 'Source 1: Annual report' }).click()
  await page.getByRole('link', { name: 'Open page 2' }).click()
  const frame = page.locator('iframe[title="PDF"]')
  await expect(frame).toHaveAttribute('src', /^blob:.*#page=2$/)
  await expectAccessible(page)

  await page.goto('/')
  await page.getByLabel('Ask a question').fill('What price is the sofa?')
  await page.keyboard.press('Enter')
  await page.getByRole('button', { name: 'Source 1: prices' }).click()
  await page.getByRole('link', { name: 'Open in the document' }).click()
  await expect(page.getByRole('row', { name: /Sofa/ })).toBeVisible()
  await expectAccessible(page)
})

test('files stay chosen after other changes in the upload window', async ({ page, world }) => {
  await signIn(page, world.admin, '/documents')
  await page.getByRole('button', { name: 'Upload documents' }).click()
  const dialog = page.getByRole('dialog')
  const files = dialog.getByLabel(/Drop files here/)
  const closed = dialog.getByLabel(/Keep closed to everyone/)
  const note = (name: string) => ({ name, mimeType: 'text/plain', buffer: Buffer.from(name) })

  await closed.check()
  await files.setInputFiles(note('first.txt'))
  await expect(dialog.getByRole('button', { name: 'Upload 1 file' })).toBeEnabled()
  await closed.uncheck()
  await files.setInputFiles([note('second.txt'), note('third.txt')])
  await dialog.getByRole('button', { name: 'Upload 3 files' }).click()
  await expect(dialog.getByText('Uploaded')).toHaveCount(3)
})

test('a document is replaced, restored, closed and deleted', async ({ page, world }) => {
  test.setTimeout(150_000)
  const { api, handbook, admin } = world
  const id = await api.upload(handbook.collection, 'policy.md', HANDBOOK, 'text/markdown')
  await signIn(page, admin, `/documents/${id}`)
  await expect(page.getByRole('heading', { name: 'policy', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Show passages' }).click()
  await expect(page.getByText('Refunds take 30 days.')).toBeVisible()
  await expectAccessible(page)

  await page.getByLabel('Upload new version').setInputFiles({
    name: 'policy.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# Policy\n\nRefunds take 14 days.\n'),
  })
  const versions = page.getByRole('region', { name: 'Versions' })
  await expect(versions.getByRole('row', { name: /^2 / })).toContainText('In use', { timeout: 60_000 })
  await versions.getByRole('button', { name: 'Use this version' }).click()
  await expect(versions.getByRole('row', { name: /^3 / })).toContainText('In use', { timeout: 60_000 })

  await page.getByRole('button', { name: 'Change access' }).click()
  await page.getByLabel('Nobody', { exact: true }).check()
  await page.getByLabel(/Max Member/).check()
  await expectAccessible(page)
  await page.getByRole('button', { name: 'Save access' }).click()
  await expect(page.getByText('Only people chosen here: 1 person.')).toBeVisible()

  await page.getByRole('button', { name: 'Edit' }).click()
  await page.getByLabel('Title').fill('Refund policy')
  await page.getByRole('button', { name: 'Save document' }).click()
  await expect(page.getByRole('heading', { name: 'Refund policy', level: 1 })).toBeVisible()

  await page.getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('button', { name: 'Delete document' }).click()
  await expect(page.getByRole('heading', { name: 'Documents', level: 1 })).toBeVisible()
  await expect(page.getByRole('row', { name: /Refund policy/ })).toBeHidden()
  await page.getByLabel('Status').selectOption('Deleted')
  await page.getByRole('row', { name: /Refund policy/ }).getByRole('button', { name: 'Restore' }).click()
  await expect(page.getByText('Document restored')).toBeVisible()
  await page.getByLabel('Status').selectOption('All')
  await expect(page.getByRole('link', { name: 'Refund policy' })).toBeVisible()
})
